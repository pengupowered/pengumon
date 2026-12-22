"""Times that repeat: loss that keeps coming back within a few minutes of the same local time. Pure: no database, no clock.

`find_repeats` takes the losses (incidents and brief losses), the days that were watched and, when the router gives them, the
WAN's peaks near that time; reports/repeats.py reads those and says the result in words. Times are the wall clock's in the
zone asked for, so a job at 04:52 stays at 04:52 when the clocks change.

A finding has to pass a chance model, because any list of losses has some that lie close together:

* **The time.** The question is how likely it is that so many *different days* have a loss within `widths` minutes of each
  other when each loss could have come at any minute. A day's chance is its rate of losses times the width. The rate is the
  highest of three: that day's losses over the whole day, that day's losses within an hour of the time, and all days' losses
  within two hours of it, so neither a day on which the line kept dropping nor a bad time of day (every evening) looks like
  a schedule. The chance of that many days or more is bounded from above (Chernoff's bound for independent days of unequal chance)
  and multiplied by everything that was tried: every loss as the start of the stretch, every width, every window. The
  result must be under `max_chance`.
* **The rhythm** (every day, every N days, weekly) is only named when the days themselves say so: the chance that days
  picked at random from the watched ones would keep to one such schedule, times all schedules tried, must be under
  `max_rhythm_chance`. A home job often costs a probe only now and then; when the losses come while the line is
  busy and at that time is busy on a schedule, the busy days give the rhythm, and the losses are counted against it.
* **It must still be going on:** a pattern whose last expected days all passed without a loss, more of them than chance
  explains, is over and is not reported.
"""

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

DAY_MINUTES = 1440.0
WEEK = 7


@dataclass(frozen=True)
class Rules:
    """Every number the finder decides by."""
    windows: Tuple[int, ...] = (14, 30, 90)   # days looked back, the shortest with an answer wins
    widths: Tuple[float, ...] = (2.0, 6.0)    # minutes the losses may lie apart
    min_days: int = 4                         # different days with a loss, at least
    max_chance: float = 0.001                 # the time: the most a chance finding may be likely, all tries counted
    tolerance: float = 3.0                    # minutes either side of the time a loss belongs to it
    same_day_minutes: float = 60.0            # the day's own rate near the time: this far either side
    all_days_minutes: float = 120.0           # every day's rate near the time: this far either side
    max_period: int = WEEK                    # every 1 to 7 days
    max_rhythm_chance: float = 0.02
    off_share: float = 0.1                    # days off the schedule allowed, as a share of the evidence
    min_rate: float = 0.5                     # evidence on at least this share of the schedule's days
    daily_rate: float = 0.9                   # "every day" from here ...
    most_rate: float = 0.65                   # ... and "most days" from here (every second day is 0.5 to 0.6)
    over_chance: float = 0.05                 # quiet this long by chance is less likely than this: the pattern is over
    burst_share: float = 0.8                  # losses that came while the line was busy, at least this share
    burst_other_share: float = 0.25           # without a rhythm: the other days busy then, at most this share
    burst_floor_mbps: Tuple[float, float] = (10.0, 2.0)   # (download, upload): less is no burst
    burst_factor: float = 3.0                 # the peak against the one shortly before
    max_found: int = 3
    max_losses: int = 5000                    # the newest ones; a line that drops more often has no schedule to find


RULES = Rules()


@dataclass(frozen=True)
class Loss:
    """One loss: an incident (`id`) or a brief loss (`id` None)."""
    start: float
    end: float
    id: Optional[int] = None
    cause: str = "unknown"      # the cause category (incidents.taxonomy)


@dataclass(frozen=True)
class Rhythm:
    every: int                  # days between two; 1 is every day (or most days)
    phase: int                  # day ordinal modulo `every`
    rate: float                 # share of the schedule's days the evidence was on
    chance: float

    def due(self, day: int) -> bool:
        return day % self.every == self.phase


@dataclass
class Repeat:
    minute: float                       # local minutes after midnight
    chance: float
    losses: List[Loss]                  # oldest first
    seen: List[int]                     # the days (ordinals) with a loss, oldest first
    expected: List[int]                 # the days it could have come (the schedule's, else every watched day), oldest first
    rhythm: Optional[Rhythm] = None
    window_days: int = 0
    busy_days: Set[int] = field(default_factory=set)      # watched days with a burst of traffic at the time
    traffic_days: Set[int] = field(default_factory=set)   # days whose WAN rates are stored
    busy: Optional[bool] = None         # the losses came while the line was busy; None: not known


@dataclass(frozen=True)
class Peaks:
    """The WAN's highest rates on one day around the time, and shortly before it (Mbit/s: download, upload)."""
    near: Tuple[float, float]
    before: Tuple[float, float]


def local_place(ts: float, tz: tzinfo) -> Tuple[int, float]:
    """(day ordinal, minutes after midnight) on the wall clock in `tz`."""
    d = datetime.fromtimestamp(ts, tz)
    return d.toordinal(), d.hour * 60 + d.minute + (d.second + d.microsecond / 1e6) / 60


def apart(a: float, b: float) -> float:
    """Minutes between two times of day, the short way round midnight."""
    d = abs(a - b) % DAY_MINUTES
    return min(d, DAY_MINUTES - d)


def moment(day: int, minute: float, tz: tzinfo) -> float:
    """The epoch at which the clock reads `minute` on the day (ordinal); the first of two in the hour that comes twice."""
    d = date.fromordinal(day)
    return (datetime(d.year, d.month, d.day, tzinfo=tz) + timedelta(minutes=minute)).timestamp()


def tail_bound(expected: float, k: int) -> float:
    """At most how likely k or more of independent events are when `expected` of them are expected (Chernoff)."""
    if k <= expected or k <= 0:
        return 1.0
    if expected <= 0:
        return 0.0
    return min(1.0, math.exp(k - expected + k * math.log(expected / k)))


# --- the time ------------------------------------------------------------------------------------------------------

class _Placed:
    """The losses of a window by time of day, with what the rates need."""

    def __init__(self, losses: Sequence[Loss], tz: tzinfo, first_day: int):
        rows = [(m, d, loss) for loss in losses for d, m in (local_place(loss.start, tz),) if d >= first_day]
        rows.sort(key=lambda r: (r[0], r[1]))
        self.rows = rows
        self.minutes = [r[0] for r in rows]
        self.by_day: Dict[int, List[float]] = defaultdict(list)
        for m, d, _ in rows:
            self.by_day[d].append(m)

    def between(self, start: float, width: float) -> List[Tuple[float, int, Loss]]:
        """The losses with a time in [start, start + width] minutes, as (minutes after start, the day `start` is on, loss):
        one just after midnight belongs to the day before."""
        end = start + width
        out = [(m - start, d, x) for m, d, x in self.rows[bisect_left(self.minutes, start):bisect_right(self.minutes, end)]]
        if end >= DAY_MINUTES:
            out += [(m + DAY_MINUTES - start, d - 1, x) for m, d, x in self.rows[:bisect_right(self.minutes, end - DAY_MINUTES)]]
        return out

    def count(self, start: float, width: float) -> int:
        """How many `between` gives, without making the list."""
        end = start + width
        n = bisect_right(self.minutes, end) - bisect_left(self.minutes, start)
        return n + (bisect_right(self.minutes, end - DAY_MINUTES) if end >= DAY_MINUTES else 0)

    def rate_near(self, start: float, width: float, days: int, reach: float) -> float:
        """Losses per minute and day within `reach` minutes of the stretch's middle, the stretch itself left out."""
        around = self.count((start + width / 2 - reach) % DAY_MINUTES, 2 * reach) - self.count(start, width)
        return max(0, around) / (2 * reach - width) / days


def _expected_days(placed: _Placed, start: float, width: float, anchor_day: int, days: int, pooled: float,
                   rules: Rules) -> float:
    """How many other days are expected to have a loss in the stretch by chance: each at the highest of the module
    docstring's three rates (`pooled` is the third)."""
    center = (start + width / 2) % DAY_MINUTES
    total = 0.0
    busy_days = 0
    for day, minutes in placed.by_day.items():
        if day == anchor_day:
            continue
        busy_days += 1
        own = sum(1 for m in minutes if width / 2 < apart(m, center) <= rules.same_day_minutes)
        rate = max(len(minutes) / DAY_MINUTES, own / (2 * rules.same_day_minutes - width), pooled)
        total += 1 - math.exp(-rate * width)
    return total + (days - 1 - min(days - 1, busy_days)) * (1 - math.exp(-pooled * width))


def find_time(placed: _Placed, days: int, rules: Rules = RULES) -> Optional[Tuple[float, float]]:
    """(minute of the day, chance) of the time whose losses are least likely to be chance; None when none passes."""
    n = len(placed.rows)
    tries = n * len(rules.widths) * len(rules.windows)
    best: Optional[Tuple[float, float]] = None
    for width in rules.widths:
        for start, day, _ in placed.rows:
            most = min(days, placed.count(start, width))
            if most < rules.min_days:
                continue
            # a first look with the third rate alone and every loss on a day of its own: cheap, and never the stricter
            pooled = placed.rate_near(start, width, days, rules.all_days_minutes)
            if tail_bound((days - 1) * (1 - math.exp(-pooled * width)), most - 1) * tries > rules.max_chance:
                continue
            hits = placed.between(start, width)
            found = {d for _, d, _ in hits}
            if len(found) < rules.min_days:
                continue
            chance = tail_bound(_expected_days(placed, start, width, day, days, pooled, rules), len(found) - 1) * tries
            if chance <= rules.max_chance and (best is None or chance < best[1]):
                first: Dict[int, float] = {}
                for offset, d, _ in hits:
                    first[d] = min(offset, first.get(d, offset))
                offsets = sorted(first.values())
                best = ((start + offsets[len(offsets) // 2]) % DAY_MINUTES, chance)
    return best


# --- the rhythm ------------------------------------------------------------------------------------------------------

def schedule_chance(evidence: int, on: int, due: int, watched: int) -> float:
    """How likely at least `on` of `evidence` days, picked at random from `watched`, are among the `due` ones."""
    total = math.comb(watched, evidence)
    return sum(math.comb(due, k) * math.comb(watched - due, evidence - k)
               for k in range(on, min(evidence, due) + 1)) / total if total else 1.0


def find_rhythm(evidence: Iterable[int], watched: Iterable[int], rules: Rules = RULES) -> Optional[Rhythm]:
    """The schedule the evidence days keep to: every N days (N 2 to max_period) when chance does not explain it, else every
    or most days, else None. Judged from the first evidence day on."""
    days = set(evidence)
    if len(days) < rules.min_days:
        return None
    first = min(days)
    known = sorted({d for d in watched if d >= first} | days)
    tried = sum(range(2, rules.max_period + 1))
    best: Optional[Rhythm] = None
    for every in range(2, rules.max_period + 1):
        for phase in range(every):
            due = [d for d in known if d % every == phase]
            on = sum(1 for d in due if d in days)
            if len(days) - on > rules.off_share * len(days) or not due or on / len(due) < rules.min_rate:
                continue
            chance = schedule_chance(len(days), on, len(due), len(known)) * tried
            if chance <= rules.max_rhythm_chance and (best is None or chance < best.chance):
                best = Rhythm(every, phase, on / len(due), chance)
    if best is None and len(days) / len(known) >= rules.most_rate:
        return Rhythm(1, 0, len(days) / len(known), 0.0)
    return best


def is_over(seen: Set[int], expected: Sequence[int], rules: Rules = RULES) -> bool:
    """Whether the newest expected days without a loss are more than chance explains, at the rate it came before
    (one alone never is)."""
    quiet = 0
    for d in reversed(expected):
        if d in seen:
            break
        quiet += 1
    rate = (len(seen) + 1) / (len(expected) - quiet + 2)
    return quiet > 1 and (1 - rate) ** quiet < rules.over_chance


def _reach_back(rhythm: Rhythm, evidence: Set[int], watched: Sequence[int], start: int) -> int:
    """The first day the schedule held without a break before `start`: back until a day off it has evidence, or two due days
    running have none."""
    since, missed = start, 0
    for d in sorted((d for d in watched if d < start), reverse=True):
        if rhythm.due(d):
            missed = 0 if d in evidence else missed + 1
            if missed == 2:
                break
            if d in evidence:
                since = d
        elif d in evidence:
            break
    return since


# --- the traffic at that time ----------------------------------------------------------------------------------------

def burst_days(peaks: Mapping[int, Peaks], seen: Set[int], rules: Rules = RULES) -> Set[int]:
    """The days with a burst of WAN traffic at the time, by the size the bursts have on the days with a loss: at least half
    of it (one weak day aside), over a floor, and well over the minutes before. The direction that fits the losses better."""
    best: Set[int] = set()
    for way in (0, 1):
        sizes = sorted(peaks[d].near[way] for d in seen if d in peaks)
        if not sizes:
            return set()
        level = max(rules.burst_floor_mbps[way], sizes[len(sizes) // 5] / 2)
        days = {d for d, p in peaks.items() if p.near[way] >= level and p.near[way] >= rules.burst_factor * p.before[way]}
        if len(days & seen) > len(best & seen) or (len(days & seen) == len(best & seen) and len(days) > len(best)):
            best = days
    return best


# --- all of it -------------------------------------------------------------------------------------------------------

def _repeat(placed_all: _Placed, minute: float, chance: float, days: int, today: int, watched: Sequence[int],
            peaks: Mapping[int, Peaks], rules: Rules) -> Optional[Repeat]:
    """The finding at `minute`: its losses, rhythm and traffic; None when it is over."""
    start = (minute - rules.tolerance) % DAY_MINUTES
    shift = 1 if start > minute else 0   # the stretch begins before midnight: its day is the one before
    mine = sorted(((d + shift, x) for _, d, x in placed_all.between(start, 2 * rules.tolerance)), key=lambda r: r[1].start)
    first_day = today - days + 1
    seen_all = {d for d, _ in mine}
    seen = {d for d in seen_all if d >= first_day}
    known_traffic = seen & set(peaks)
    bursts = burst_days(peaks, seen, rules) if known_traffic else set()
    busy = None if len(known_traffic) < 2 else len(known_traffic & bursts) >= rules.burst_share * len(known_traffic)
    rhythm, evidence, ground = None, seen_all, sorted(set(watched) | seen_all)
    if busy:
        traffic = sorted(peaks)
        rhythm = find_rhythm({d for d in bursts if d >= first_day}, [d for d in traffic if d >= first_day], rules)
        if rhythm is not None and sum(rhythm.due(d) for d in known_traffic) < (1 - rules.off_share) * len(known_traffic):
            rhythm = None
        if rhythm is not None:
            evidence, ground = bursts, traffic
        else:   # busy then on other days as often: the traffic says nothing about the losses
            others = [d for d in traffic if d >= first_day and d not in seen]
            busy = bool(others) and sum(d in bursts for d in others) <= rules.burst_other_share * len(others)
    if rhythm is None:
        rhythm = find_rhythm(seen, [d for d in watched if d >= first_day], rules)
    since = first_day
    if rhythm is not None:
        since = _reach_back(rhythm, evidence, ground, min(d for d in evidence if d >= first_day))
    expected = sorted({d for d in set(watched) | seen_all if d >= since and (rhythm is None or rhythm.due(d))})
    kept = {d for d in seen_all if d >= since}
    if is_over(kept & set(expected), expected, rules):
        return None
    return Repeat(minute=minute, chance=chance, losses=[x for d, x in mine if d >= since], seen=sorted(kept & set(expected)),
                  expected=expected, rhythm=rhythm, window_days=days, busy=busy,
                  busy_days={d for d in bursts if d >= since} if busy else set(), traffic_days={d for d in peaks if d >= since})


def candidate_times(losses: Sequence[Loss], now: float, tz: tzinfo, rules: Rules = RULES) -> List[Tuple[int, float, float]]:
    """(window days, minute, chance) of every time that passes, the shortest window first: the caller reads the traffic at
    those minutes only. Losses near a time already found on its days are not a second finding."""
    losses = sorted(losses, key=lambda x: x.start)[-rules.max_losses:]
    today = local_place(now, tz)[0]
    out: List[Tuple[int, float, float]] = []
    for days in rules.windows:
        rest = list(losses)
        for _ in range(rules.max_found):
            placed = _Placed(rest, tz, today - days + 1)
            found = find_time(placed, days, rules)
            if found is None:
                break
            out.append((days, *found))
            near = {id(x) for _, _, x in placed.between((found[0] - rules.same_day_minutes / 2) % DAY_MINUTES, rules.same_day_minutes)}
            rest = [x for x in rest if id(x) not in near]
    return out


def find_repeats(losses: Sequence[Loss], now: float, tz: tzinfo, watched: Mapping[int, Set[int]],
                 peaks: Mapping[int, Mapping[int, Peaks]], rules: Rules = RULES,
                 candidates: Optional[Sequence[Tuple[int, float, float]]] = None) -> List[Repeat]:
    """The repeating times, the surest first. `candidates`: candidate_times' answer; `watched` and `peaks` by its minute
    (whole): the days with probes at that time, and the WAN's peaks per day. For a time found in more than one window
    the shortest that shows its rhythm counts, else the shortest."""
    if candidates is None:
        candidates = candidate_times(losses, now, tz, rules)
    if not candidates:
        return []
    today = local_place(now, tz)[0]
    placed = _Placed(sorted(losses, key=lambda x: x.start)[-rules.max_losses:], tz, today - max(rules.windows) + 1)
    groups: List[List[Repeat]] = []
    for days, minute, chance in candidates:
        key = int(minute)
        found = _repeat(placed, minute, chance, days, today, sorted(watched.get(key, ())), peaks.get(key, {}), rules)
        if found is None:
            continue
        group = next((g for g in groups if apart(g[0].minute, minute) <= 2 * rules.tolerance), None)
        if group is None:
            groups.append([found])
        else:
            group.append(found)
    best = [next((r for r in g if r.rhythm is not None), g[0]) for g in groups]
    return sorted(best, key=lambda r: r.chance)[:rules.max_found]


# --- the device ------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class DeviceRules:
    min_days: int = 4                  # days with its traffic at the time, at least
    min_other_days: int = 3            # and other days to compare with
    min_bytes: int = 20 * 10**6        # moved in that hour, on a typical one of those days
    factor: float = 5.0                # a weak one of those days against a strong other day
    max_chance: float = 0.05           # the days split like this by chance, every busy device counted
    lead: float = 3.0                  # against the next device that stands out, else neither is named


DEVICE_RULES = DeviceRules()


def _rank(values: Sequence[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def standout(on: Mapping[Any, Sequence[float]], off: Mapping[Any, Sequence[float]],
             rules: DeviceRules = DEVICE_RULES) -> Optional[Any]:
    """The device whose traffic in the time's hour stands out on the days it is due (`on`: device to bytes, one per day)
    against the others (`off`: that hour on the other days; for a daily time, the same days' other hours).
    None when none does clearly, or two do about equally."""
    heavy = sum(1 for v in on.values() if v and max(v) >= rules.min_bytes)
    found = []
    for who, mine in on.items():
        others = off.get(who) or ()
        if len(mine) < rules.min_days or len(others) < rules.min_other_days:
            continue
        usual = _rank(mine, 0.5)
        if usual < rules.min_bytes or _rank(mine, 0.2) < rules.factor * _rank(others, 0.8):
            continue
        # how likely the days split as they do: the due days hold this many of the device's busy days by chance
        level = _rank(mine, 0.2)
        busy_on, busy_off = sum(v >= level for v in mine), sum(v >= level for v in others)
        chance = schedule_chance(busy_on + busy_off, busy_on, len(mine), len(mine) + len(others)) * max(1, heavy)
        if chance <= rules.max_chance:
            found.append((usual, who))
    found.sort(key=lambda f: -f[0])
    if not found or (len(found) > 1 and found[0][0] < rules.lead * found[1][0]):
        return None
    return found[0][1]
