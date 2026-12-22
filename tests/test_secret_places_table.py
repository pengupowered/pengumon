"""What a settings change does to where the stored secrets may go, one row per branch: SettingsManager.validate (which
errors, warnings and "needs the current password" it answers, and which places it writes), and, for every kind of
secret and source, that the senders and the page agree about where a secret goes.

The rows were recorded from the code before the rules moved to pengumon.secret_rules, so a changed row is a changed
rule. The HTTP routes, end to end: tests/test_secret_binding.py."""

import re

import pytest

from pengumon import secret_binding as binding
from pengumon.settings import manager as manager_module

from settings_helpers import OWNER_SHAPED, make_manager

A, B, C = "http://192.0.2.10/a", "http://192.0.2.20/b", "http://192.0.2.30/c"
NTFY, NTFY_TOPIC, NTFY_ELSEWHERE = "https://ntfy.example.com/one", "https://ntfy.example.com/two", "https://192.0.2.99/t"
NTFY_PLACE, ELSEWHERE_PLACE = '"https://ntfy.example.com:443"', '"https://192.0.2.99:443"'
ROUTER = '["asuswrt","http://192.168.88.1:80",true,null]'
MOVED = "http://192.0.2.66"
ENV_TOK, ENV_NTFY = "PENGUMON_WEBHOOK_SECRET_TOK", "PENGUMON_NOTIFY_TOKEN"
ENV_ROUTER = "PENGUMON_DEVICE_ROUTER_PASSWORD"

# Alpha and Beta name the header secret "tok", Gamma has no header
HOOKS = f"""\
notifications:
  webhooks:
    - {{id: a, name: Alpha, url: "{A}", headers: {{X-T: "secret:tok"}}}}
    - {{id: b, name: Beta, url: "{B}", headers: {{X-T: "secret:tok"}}}}
    - {{id: c, name: Gamma, url: "{C}"}}
"""

MESSAGES = {  # the exact sentences, by the short name the rows use
    "PASSWORD-device": r"Device (\S+) needs the current password: it changes where a password or the alerts are sent",
    "PASSWORD-address": r"A new alert address needs the current password: .*",
    "PASSWORD-alert-link": r"A new link in every alert needs the current password: .*",
    "PASSWORD-header-link": r"A new link in the header needs the current password: .*",
    "PASSWORD-another-webhook": r"A header secret for another webhook needs the current password: .*",
    "PASSWORD-another-value": r"Another value for a header secret needs the current password: .*",
    "PASSWORD-another-server": r"The ntfy token for another server needs the current password: .*",
    "PASSWORD-another-token": r"Another ntfy token needs the current password: .*",
    "ENTER-AGAIN": r"Enter this header secret again: it was entered for another webhook or address, and is only sent there\.",
    "HELD-header": r"The header secret (\S+) comes from (.+), which goes only to the webhooks and addresses it was used at "
                   r"before\. To send it to this one too, type the same value in the header's box\.",
    "HELD-ntfy": r"The ntfy token comes from (\S+), which goes only to the ntfy servers it was used at before\. To send it to "
                 r"the new address, type the same token in its box\.",
    "HELD-device": r"The password of (\S+) comes from (.+), which goes only where it was used before: after saving, it is not "
                   r"sent to this address, kind or certificate check until you enter the same password with Set up\.",
    "REMOVES-device": r"Saving removes the saved password of (\S+): its address, kind or certificate check changed, and a "
                      r"password is only sent where it was entered\. Enter it again with Set up\.",
    "REMOVES-ntfy": r"Saving removes the ntfy token: it was entered for another ntfy address, and is only sent there\. Enter it "
                    r"again with the new address\.",
    "LEFT-OUT": r"The header secret (\S+) goes only to the webhooks it was typed for: (.+) (names?) it too but will not get "
                r"it\. Type it in that webhook's box to send it there\.",
    "ONLY-IF-SAME": r"The header secret (\S+) also goes to (.+) now: (it keeps|they keep) it only if you typed the same "
                    r"value\. Type it in that webhook's box to be sure\.",
    "STALE": re.escape(manager_module.STALE_ADDRESS),
    "LOCKED": r"Too many wrong tries for this password: .*",
    "NOT-THE-VALUE": r"not the value of (.+): type that same value to send it here, or change it there",
    "SET-BY": r"set by (.+); change it there",
    "NOT-SET": r"this header secret is not set",
    "IN-USE": r"a header secret this webhook uses can't be cleared",
}


def _short(entry: dict) -> str:
    for name, pattern in MESSAGES.items():
        found = re.fullmatch(pattern, entry["message"])
        if found:  # (a secret file by its name: its folder is the test's)
            return " ".join([entry["where"], name, *(re.sub(r"\S*[\\/]run-secrets[\\/]", "", g) for g in found.groups())])
    return f"{entry['where']} ? {entry['message']}"


def _outcome(manager, checked) -> list:
    """Everything the check decided, one line each. Never a value: "store" names the secret only."""
    lines = [f"error {_short(e)}" for e in checked.errors]
    lines += [f"warn {_short(w)}" for w in checked.warnings]
    lines += [f"move {_short(m)}" for m in checked.moves]
    for path, value in binding.leaves(checked.secret_updates):
        name = ".".join(path)
        if path == binding.SALT_PATH:
            continue
        if path[:2] == (binding.BOUND, binding.SOURCES):
            record = binding.decode(value)
            assert isinstance(record["fp"], str)
            lines.append(f"record {path[2]} -> {' '.join(record['places']) or 'nowhere'} last {record.get('last')}")
        elif path[:2] == (binding.BOUND, "devices"):
            assert binding.is_enter_again(value) and binding.enter_again_fingerprint(value).startswith("scrypt:")
            assert manager.secrets.get(binding.SALT_PATH) or binding.SALT_PATH in binding.leaf_paths(checked.secret_updates)
            lines.append(f"mark {path[2]} enter-again last {binding.enter_again_origin(value)}")
        elif path[0] == binding.BOUND:
            lines.append(f"bind {name[len('bound.'):]} -> {value}")
        else:
            lines.append(f"store {name}")
    lines += [f"remove {'.'.join(path)}" for path in checked.secret_removals]
    lines += [f"confirmed {slot}" for slot in sorted(checked.confirmed)]
    lines += [f"guess {key}" for key in sorted(checked.guessed)]
    if checked.status != 422 or checked.detail:
        why = "STALE" if checked.detail == manager_module.STALE_ADDRESS else "LOCKED" if checked.detail else "-"
        lines.append(f"status {checked.status} {why}")
    return lines


def _pairs(*pairs) -> str:
    return binding.header_users(pairs)


def _place(*pair) -> str:
    return binding.encode(list(pair))


def _stored_tok(*pairs, value="T") -> dict:
    return {"webhooks": {"tok": value}, "bound": {"webhooks": {"tok": _pairs(*pairs)}}}


def _record(key, *places) -> dict:
    return {"bound": {"sources": {key: binding.encode({"fp": "old", "places": list(places)})}}}


TOK_KEY, FILE_KEY = f"env:{ENV_TOK}", "file:webhook:pengumon_webhook_tok"
STORED_A = {"secrets": _stored_tok(("a", A))}
STORED_AB = {"secrets": _stored_tok(("a", A), ("b", B))}
ENV_A = {"environ": {ENV_TOK: "T"}, "secrets": _record(TOK_KEY, _place("a", A))}
ENV_AB = {"environ": {ENV_TOK: "T"}, "secrets": _record(TOK_KEY, _place("a", A), _place("b", B))}
FILE_A = {"files": {"pengumon_webhook_tok": "T"}, "secrets": _record(FILE_KEY, _place("a", A))}
FILE_AB = {"files": {"pengumon_webhook_tok": "T"}, "secrets": _record(FILE_KEY, _place("a", A), _place("b", B))}
STORED_NTFY = {"secrets": {"ntfy": {"url": NTFY, "token": "tk"}, "bound": {"ntfy": NTFY_PLACE}}}
ENV_NTFY_ON = {"environ": {ENV_NTFY: "tk"}, "secrets": {"ntfy": {"url": NTFY}, **_record(f"env:{ENV_NTFY}", NTFY_PLACE)}}
STORED_ROUTER = {"secrets": {"devices": {"router": {"password": "pw"}}, "bound": {"devices": {"router": ROUTER}}}}
STORED_PRIVACY = {"secrets": {"devices": {"router": {"privacy_password": "pv"}}, "bound": {"devices": {"router": ROUTER}}}}
ENV_AB_AND_ROUTER = {"environ": {ENV_TOK: "T", ENV_ROUTER: "pw"}, "secrets": {"bound": {"sources": {
    **ENV_AB["secrets"]["bound"]["sources"], **_record(f"env:{ENV_ROUTER}", ROUTER)["bound"]["sources"]}}}}
ENV_ROUTER_ON = {"environ": {ENV_ROUTER: "pw"}, "secrets": _record(f"env:{ENV_ROUTER}", ROUTER)}


async def _manager(tmp_path, *, secrets=None, environ=None, files=None, after=None, text=OWNER_SHAPED + HOOKS,
                   password=False):
    manager, _ = await make_manager(tmp_path, text, secrets=secrets or {}, environ=environ, load=False)
    if files:
        folder = tmp_path / "run-secrets"
        folder.mkdir()
        for name, value in files.items():
            (folder / name).write_text(value)
            (folder / name).chmod(0o600)
        manager._secrets_dir = folder
    manager._token_set = lambda: password
    await manager.load()
    if after is not None:
        after(manager)
    return manager


def _hooks(manager, *drop, add=(), **change) -> dict:
    """The stored webhooks as a change: without `drop`, with a field of one changed (a={"name": ...}), plus `add`."""
    items = [{**i, **change.get(i["id"], {})} for i in manager.list_items("webhooks") if i["id"] not in drop]
    return {"webhooks": items + list(add)}


def _devices(manager, *drop, **change) -> dict:
    return {"devices": [{**d, **change.get(d["id"], {})} for d in manager.list_items("devices") if d["id"] not in drop]}


def _tags(manager, **wrong) -> dict:
    return {**{s: manager.slot_tag(s) for s in manager.slots() if s.endswith(".url")},
            **{k.replace("__", "."): v for k, v in wrong.items()}}


def _change(values=None, lists=None, secrets=None, targets=None, shown=None, compare=True, owner=False):
    """One change; `lists` and `shown` are made from the manager."""
    return {"values": values or {}, "lists": lists or (lambda m: {}), "secrets": secrets or {}, "targets": targets,
            "shown": shown or (lambda m: None), "compare": compare, "owner": owner}


TOK = "webhook_header.tok"
TWO_NAMES = HOOKS.replace('b, name: Beta, url: "%s", headers: {X-T: "secret:tok"' % B,
                          'b, name: Beta, url: "%s", headers: {X-T: "secret:Tok"' % B)  # one variable for both names
NAMELESS = HOOKS.replace("name: Beta, ", "")
NEW = {"id": "n", "name": "New", "format": "json", "headers": {"X-T": "secret:tok"}}
N = "http://192.0.2.40/n"

ROWS = {}


def _unbound(*path):
    """Afterwards the binding `path` is gone (a file edited by hand)."""
    return lambda manager: manager.secrets.remove((binding.BOUND, *path))


def _damaged(*path):
    """Afterwards the binding `path` cannot be read."""
    return lambda manager: manager.secrets.write(binding.nested((binding.BOUND, *path), "not json"))


def _bound_to(place):
    """Afterwards the router's saved password is bound to `place`."""
    return lambda manager: manager.secrets.write({"bound": {"devices": {"router": place}}})


def _guessed(key):
    """Someone guessed this secret wrong five times."""
    return lambda manager: [binding.CONFIRM_GUARD.wrong(key) for _ in range(binding.CONFIRM_GUARD.LIMIT)]


def _row(name, world, change, *expected):
    assert name not in ROWS, name
    ROWS[name] = (world, change, list(expected))


# header secrets saved in the settings -------------------------------------------------------------

_row("header stored: the webhooks saved unchanged, all allowed", STORED_AB,
     _change(lists=_hooks))
_row("header stored: another webhook names it", STORED_A,
     _change(lists=_hooks),
     "error secrets.webhook_header.tok ENTER-AGAIN")
_row("header stored: a change of something else is not asked", STORED_A,
     _change(values={"line.isp_name": "X"}))
_row("header stored: a webhook re-pointed", STORED_AB,
     _change(secrets={"webhook.a.url": A + "/2"}),
     "error secrets.webhook_header.tok ENTER-AGAIN",
     "move secrets.webhook.a.url PASSWORD-address",
     "store webhook_urls.a",
     'bind webhooks.tok -> [["b","http://192.0.2.20/b"]]')
_row("header stored: a webhook without the header re-pointed", STORED_AB,
     _change(secrets={"webhook.c.url": C + "/2"}),
     "move secrets.webhook.c.url PASSWORD-address",
     "store webhook_urls.c")
_row("header stored: a webhook's URL typed the same", STORED_AB,
     _change(secrets={"webhook.a.url": f" {A} "}),
     "store webhook_urls.a")
_row("header stored: a new webhook names it", STORED_AB,
     _change(lists=lambda m: _hooks(m, add=[NEW]), secrets={"webhook.n.url": N}),
     "error secrets.webhook_header.tok ENTER-AGAIN",
     "move secrets.webhook.n.url PASSWORD-address",
     "store webhook_urls.n")
_row("header stored: typed the same for the webhook it goes to", STORED_A,
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}),
     "warn secrets.webhook_header.tok LEFT-OUT tok Beta names",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]')
_row("header stored: typed the same for another webhook", STORED_A,
     _change(secrets={TOK: "T"}, targets={TOK: ["b"]}),
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Alpha it keeps",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"],["b","http://192.0.2.20/b"]]')
_row("header stored: typed the same for both", STORED_AB,
     _change(secrets={TOK: "T"}, targets={TOK: ["a", "b"]}),
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"],["b","http://192.0.2.20/b"]]')
_row("header stored: another value for the webhook it goes to", STORED_A,
     _change(secrets={TOK: "U"}, targets={TOK: ["a"]}),
     "warn secrets.webhook_header.tok LEFT-OUT tok Beta names",
     "move secrets.webhook_header.tok PASSWORD-another-value",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]',
     "guess saved:webhook_header.tok")
_row("header stored: another value for another webhook", STORED_A,
     _change(secrets={TOK: "U"}, targets={TOK: ["b"]}),
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Alpha it keeps",
     "move secrets.webhook_header.tok PASSWORD-another-value",
     "store webhooks.tok",
     'bind webhooks.tok -> [["b","http://192.0.2.20/b"]]',
     "guess saved:webhook_header.tok")
_row("header stored: another value while two others keep it", STORED_AB,
     _change(secrets={TOK: "U"}, targets={TOK: []}),
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Alpha, Beta they keep",
     "move secrets.webhook_header.tok PASSWORD-another-value",
     "store webhooks.tok",
     "bind webhooks.tok -> []",
     "guess saved:webhook_header.tok")
_row("header stored: validation does not say whether it is the same", STORED_A,
     _change(secrets={TOK: "T"}, targets={TOK: ["b"]}, compare=False),
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Alpha it keeps",
     "move secrets.webhook_header.tok PASSWORD-another-value",
     "store webhooks.tok",
     'bind webhooks.tok -> [["b","http://192.0.2.20/b"]]')
_row("header stored: typed for a webhook that does not name it", STORED_A,
     _change(secrets={TOK: "T"}, targets={TOK: ["c"]}),
     "warn secrets.webhook_header.tok LEFT-OUT tok Beta names",
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Alpha it keeps",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]')
_row("header stored: typed with a re-pointed webhook", STORED_AB,
     _change(secrets={TOK: "T", "webhook.a.url": A + "/2"}),
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Beta it keeps",
     "move secrets.webhook.a.url PASSWORD-address",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     "store webhooks.tok",
     "store webhook_urls.a",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a/2"],["b","http://192.0.2.20/b"]]')
_row("header stored: typed with a new webhook", STORED_AB,
     _change(lists=lambda m: _hooks(m, add=[NEW]), secrets={TOK: "T", "webhook.n.url": N}),
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Alpha, Beta they keep",
     "move secrets.webhook.n.url PASSWORD-address",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     "store webhooks.tok",
     "store webhook_urls.n",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"],["b","http://192.0.2.20/b"],["n","http://192.0.2.40/n"]]')
_row("header stored: typed with a changed webhook", STORED_A,
     _change(lists=lambda m: _hooks(m, b={"name": "Beta 2"}), secrets={TOK: "T"}),
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Alpha it keeps",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"],["b","http://192.0.2.20/b"]]')
_row("header stored: cleared while in use", STORED_AB,
     _change(lists=_hooks, secrets={TOK: ""}),
     "error secrets.webhook_header.tok IN-USE",
     "error secrets.webhook_header.tok IN-USE",
     "remove webhooks.tok",
     "remove bound.webhooks.tok")
_row("header stored: a webhook removed", STORED_AB,
     _change(lists=lambda m: _hooks(m, "b")),
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]',
     "remove webhook_urls.b")
_row("header stored: a webhook no longer names it", STORED_AB,
     _change(lists=lambda m: _hooks(m, b={"headers": {}})),
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]')
_row("header stored: every webhook that names it removed", STORED_AB,
     _change(lists=lambda m: _hooks(m, "a", "b")),
     "bind webhooks.tok -> []",
     "remove webhook_urls.a",
     "remove webhooks.tok",
     "remove webhook_urls.b",
     "remove webhooks.tok",
     "remove bound.webhooks.tok")
_row("header stored: a webhook removed and the secret typed", STORED_AB,
     _change(lists=lambda m: _hooks(m, "b"), secrets={TOK: "U"}, targets={TOK: ["a"]}),
     "move secrets.webhook_header.tok PASSWORD-another-value",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]',
     "remove webhook_urls.b",
     "guess saved:webhook_header.tok")
_row("header stored: no binding on record", {**STORED_AB, "after": _unbound("webhooks", "tok")},
     _change(lists=_hooks),
     "error secrets.webhook_header.tok ENTER-AGAIN")
_row("header stored: the page showed the address", STORED_AB,
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}, shown=_tags),
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Beta it keeps",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"],["b","http://192.0.2.20/b"]]')
_row("header stored: the address changed since the page showed it", STORED_AB,
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}, shown=lambda m: _tags(m, webhook__a__url="x")),
     "error secrets.webhook.a.url STALE",
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Beta it keeps",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"],["b","http://192.0.2.20/b"]]',
     "status 409 STALE")
_row("header stored: another webhook's address changed since", STORED_AB,
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}, shown=lambda m: _tags(m, webhook__b__url="x")),
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Beta it keeps",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"],["b","http://192.0.2.20/b"]]')
_row("header stored: two addresses changed since", STORED_AB,
     _change(secrets={TOK: "T"}, targets={TOK: ["b", "a"]}, shown=lambda m: {}),
     "error secrets.webhook.a.url STALE",
     "error secrets.webhook.b.url STALE",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"],["b","http://192.0.2.20/b"]]',
     "status 409 STALE")
_row("header stored: the changed address is in this save", STORED_AB,
     _change(secrets={TOK: "T", "webhook.a.url": A + "/2"}, targets={TOK: ["a"]}, shown=lambda m: {}),
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Beta it keeps",
     "move secrets.webhook.a.url PASSWORD-address",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     "store webhooks.tok",
     "store webhook_urls.a",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a/2"],["b","http://192.0.2.20/b"]]')
_row("header stored: validation does not look at what was shown", STORED_AB,
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}, shown=lambda m: {}, compare=False),
     "warn secrets.webhook_header.tok ONLY-IF-SAME tok Beta it keeps",
     "move secrets.webhook_header.tok PASSWORD-another-value",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]')
_row("header stored: not typed, nothing shown is looked at", STORED_AB,
     _change(lists=_hooks, shown=lambda m: {}))
_row("header not set: named", {},
     _change(lists=_hooks),
     "error secrets.webhook_header.tok NOT-SET",
     "error secrets.webhook_header.tok NOT-SET")
_row("header not set: typed for the first time", {},
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}),
     "warn secrets.webhook_header.tok LEFT-OUT tok Beta names",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]')

# header secrets from the environment or a secret file ---------------------------------------------

_row("header env: the webhooks saved unchanged, all on record", ENV_AB,
     _change(lists=_hooks))
_row("header env: another webhook names it", ENV_A,
     _change(lists=_hooks),
     "warn secrets.webhook_header.tok HELD-header tok PENGUMON_WEBHOOK_SECRET_TOK")
_row("header env: a webhook re-pointed", ENV_AB,
     _change(secrets={"webhook.a.url": A + "/2"}),
     "warn secrets.webhook_header.tok HELD-header tok PENGUMON_WEBHOOK_SECRET_TOK",
     "move secrets.webhook.a.url PASSWORD-address",
     "store webhook_urls.a",
     f'record {TOK_KEY} -> ["b","http://192.0.2.20/b"] last http://192.0.2.10:80')
_row("header env: typed the same for a webhook on record", ENV_A,
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}),
     "warn secrets.webhook_header.tok LEFT-OUT tok Beta names",
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] last http://192.0.2.10:80',
     "confirmed webhook_header.tok")
_row("header env: typed the same for another webhook", ENV_A,
     _change(secrets={TOK: "T"}, targets={TOK: ["b"]}),
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] ["b","http://192.0.2.20/b"] last http://192.0.2.20:80',
     "confirmed webhook_header.tok")
_row("header env: typed the same with a new webhook", ENV_A,
     _change(lists=lambda m: _hooks(m, add=[NEW]), secrets={TOK: "T", "webhook.n.url": N}),
     "warn secrets.webhook_header.tok LEFT-OUT tok Beta names",
     "move secrets.webhook.n.url PASSWORD-address",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     "store webhook_urls.n",
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] ["n","http://192.0.2.40/n"] last http://192.0.2.40:80',
     "confirmed webhook_header.tok")
_row("header env: typed the same with a re-pointed webhook", ENV_AB,
     _change(secrets={TOK: "T", "webhook.a.url": A + "/2"}),
     "move secrets.webhook.a.url PASSWORD-address",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     "store webhook_urls.a",
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a/2"] ["b","http://192.0.2.20/b"] last http://192.0.2.10:80',
     "confirmed webhook_header.tok")
_row("header env: typed the same, no record", {**ENV_A, "after": _unbound("sources", TOK_KEY)},
     _change(secrets={TOK: "T"}, targets={TOK: ["b"]}),
     "warn secrets.webhook_header.tok LEFT-OUT tok Alpha names",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     f'record {TOK_KEY} -> ["b","http://192.0.2.20/b"] last http://192.0.2.20:80',
     "confirmed webhook_header.tok")
_row("header env: another value", ENV_A,
     _change(secrets={TOK: "U"}, targets={TOK: ["a"]}),
     "error secrets.webhook_header.tok NOT-THE-VALUE the environment variable PENGUMON_WEBHOOK_SECRET_TOK",
     "warn secrets.webhook_header.tok LEFT-OUT tok Beta names",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]',
     "status 400 -")
_row("header env: cleared", ENV_A,
     _change(secrets={TOK: ""}),
     "error secrets.webhook_header.tok SET-BY the environment variable PENGUMON_WEBHOOK_SECRET_TOK",
     "status 400 -")
_row("header env: validation compares nothing", ENV_A,
     _change(secrets={TOK: "U"}, targets={TOK: ["b"]}, compare=False),
     "warn secrets.webhook_header.tok LEFT-OUT tok Alpha names",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     'bind webhooks.tok -> [["b","http://192.0.2.20/b"]]')
_row("header env: locked by wrong guesses", {**ENV_A, "after": _guessed(TOK_KEY)},
     _change(secrets={TOK: "T"}, targets={TOK: ["b"]}),
     "error secrets.webhook_header.tok LOCKED",
     "warn secrets.webhook_header.tok LEFT-OUT tok Alpha names",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     'bind webhooks.tok -> [["b","http://192.0.2.20/b"]]',
     "status 429 LOCKED")
_row("header env: locked, but the owner's password came with it", {**ENV_A, "after": _guessed(TOK_KEY)},
     _change(secrets={TOK: "T"}, targets={TOK: ["b"]}, owner=True),
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] ["b","http://192.0.2.20/b"] last http://192.0.2.20:80',
     "confirmed webhook_header.tok")
_row("header env: a webhook removed", ENV_AB,
     _change(lists=lambda m: _hooks(m, "b")),
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] last http://192.0.2.20:80',
     "remove webhook_urls.b")
_row("header env: every webhook that names it removed", ENV_AB,
     _change(lists=lambda m: _hooks(m, "a", "b")),
     f"record {TOK_KEY} -> nowhere last http://192.0.2.20:80",
     "remove webhook_urls.a",
     "remove webhooks.tok",
     "remove webhook_urls.b",
     "remove webhooks.tok",
     "remove bound.webhooks.tok")
_row("header env: a webhook removed and the secret typed", ENV_AB,
     _change(lists=lambda m: _hooks(m, "b"), secrets={TOK: "T"}, targets={TOK: ["a"]}),
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] last http://192.0.2.10:80',
     "remove webhook_urls.b",
     "confirmed webhook_header.tok")
_row("header env: a device's record is left alone", ENV_AB_AND_ROUTER,
     _change(lists=lambda m: _hooks(m, "b")),
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] last http://192.0.2.20:80',
     "remove webhook_urls.b")
_row("header env: the address changed since the page showed it", ENV_AB,
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}, shown=lambda m: {}),
     "error secrets.webhook.a.url STALE",
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] ["b","http://192.0.2.20/b"] last http://192.0.2.20:80',
     "confirmed webhook_header.tok",
     "status 409 STALE")
_row("header file: another webhook names it", FILE_A,
     _change(lists=_hooks),
     "warn secrets.webhook_header.tok HELD-header tok a secret file")
_row("header file: typed the same for another webhook", FILE_A,
     _change(secrets={TOK: "T"}, targets={TOK: ["b"]}),
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     f'record {FILE_KEY} -> ["a","http://192.0.2.10/a"] ["b","http://192.0.2.20/b"] last http://192.0.2.20:80',
     "confirmed webhook_header.tok")
_row("header file: another value", FILE_A,
     _change(secrets={TOK: "U"}, targets={TOK: ["b"]}),
     "error secrets.webhook_header.tok NOT-THE-VALUE the secret file pengumon_webhook_tok",
     "warn secrets.webhook_header.tok LEFT-OUT tok Alpha names",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     'bind webhooks.tok -> [["b","http://192.0.2.20/b"]]',
     "status 400 -")
_row("header file: a webhook removed", FILE_AB,
     _change(lists=lambda m: _hooks(m, "b")),
     f'record {FILE_KEY} -> ["a","http://192.0.2.10/a"] last http://192.0.2.20:80',
     "remove webhook_urls.b")
_row("header env: two names of one variable, both on record", {**ENV_AB, "text": OWNER_SHAPED + TWO_NAMES},
     _change(lists=_hooks))
_row("header env: two names of one variable, one typed", {**ENV_AB, "text": OWNER_SHAPED + TWO_NAMES},
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}),
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] ["b","http://192.0.2.20/b"] last http://192.0.2.20:80',
     "confirmed webhook_header.tok")
_row("header env: two names of one variable, one typed and the other's webhook re-pointed",
     {**ENV_AB, "text": OWNER_SHAPED + TWO_NAMES},
     _change(secrets={TOK: "T", "webhook.b.url": B + "/2"}, targets={TOK: ["a"]}),
     "warn secrets.webhook_header.Tok HELD-header Tok PENGUMON_WEBHOOK_SECRET_TOK",
     "move secrets.webhook.b.url PASSWORD-address",
     "store webhook_urls.b",
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] last http://192.0.2.10:80',
     "confirmed webhook_header.tok")
_row("header env: two names of one variable, one typed, the other's webhook was never on record",
     {**ENV_A, "text": OWNER_SHAPED + TWO_NAMES},
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}),
     "warn secrets.webhook_header.Tok HELD-header Tok PENGUMON_WEBHOOK_SECRET_TOK",
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] last http://192.0.2.10:80',
     "confirmed webhook_header.tok")
_row("header env: two names of one variable, both typed",
     {"environ": {ENV_TOK: "T"}, "secrets": _record(TOK_KEY), "text": OWNER_SHAPED + TWO_NAMES},
     _change(secrets={TOK: "T", "webhook_header.Tok": "T"}, targets={TOK: ["a"], "webhook_header.Tok": ["b"]}),
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     "move secrets.webhook_header.Tok PASSWORD-another-webhook",
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] ["b","http://192.0.2.20/b"] last http://192.0.2.20:80',
     "confirmed webhook_header.Tok",
     "confirmed webhook_header.tok")
_row("header env: two names of one variable, one webhook removed", {**ENV_AB, "text": OWNER_SHAPED + TWO_NAMES},
     _change(lists=lambda m: _hooks(m, "b")),
     f'record {TOK_KEY} -> ["a","http://192.0.2.10/a"] last http://192.0.2.20:80',
     "remove webhook_urls.b",
     "remove webhooks.Tok",
     "remove bound.webhooks.Tok")
_row("header: a secret and a header with a plain value", {"text": OWNER_SHAPED + HOOKS},
     _change(lists=lambda m: _hooks(m, "a", "b"), secrets={"webhook.c.url": ""}),
     "error secrets.webhook.c.url ? a webhook needs its URL",
     "remove webhook_urls.c",
     "remove webhook_urls.a",
     "remove webhooks.tok",
     "remove webhook_urls.b",
     "remove webhooks.tok",
     "remove bound.webhooks.tok")

# the ntfy token -----------------------------------------------------------------------------------

_row("ntfy stored: another topic on the same server", STORED_NTFY,
     _change(secrets={"ntfy.url": NTFY_TOPIC}),
     "move secrets.ntfy.url PASSWORD-address",
     "store ntfy.url")
_row("ntfy stored: the same address", STORED_NTFY,
     _change(secrets={"ntfy.url": NTFY}),
     "store ntfy.url")
_row("ntfy stored: another server", STORED_NTFY,
     _change(secrets={"ntfy.url": NTFY_ELSEWHERE}),
     "warn secrets.ntfy.token REMOVES-ntfy",
     "move secrets.ntfy.url PASSWORD-address",
     "store ntfy.url",
     "remove ntfy.token",
     "remove bound.ntfy")
_row("ntfy stored: the address cleared", STORED_NTFY,
     _change(secrets={"ntfy.url": ""}),
     "warn secrets.ntfy.token REMOVES-ntfy",
     "remove ntfy.url",
     "remove ntfy.token",
     "remove bound.ntfy")
_row("ntfy stored: no binding on record", {**STORED_NTFY, "after": _unbound("ntfy")},
     _change(secrets={"ntfy.url": NTFY_TOPIC}),
     "warn secrets.ntfy.token REMOVES-ntfy",
     "move secrets.ntfy.url PASSWORD-address",
     "store ntfy.url",
     "remove ntfy.token",
     "remove bound.ntfy")
_row("ntfy stored: another server and the same token", STORED_NTFY,
     _change(secrets={"ntfy.url": NTFY_ELSEWHERE, "ntfy.token": "tk"}),
     "move secrets.ntfy.url PASSWORD-address",
     "store ntfy.url",
     "store ntfy.token",
     'bind ntfy -> "https://192.0.2.99:443"')
_row("ntfy stored: another server and another token", STORED_NTFY,
     _change(secrets={"ntfy.url": NTFY_ELSEWHERE, "ntfy.token": "new"}),
     "move secrets.ntfy.url PASSWORD-address",
     "move secrets.ntfy.token PASSWORD-another-token",
     "store ntfy.url",
     "store ntfy.token",
     'bind ntfy -> "https://192.0.2.99:443"',
     "guess saved:ntfy.token")
_row("ntfy stored: the same token", STORED_NTFY,
     _change(secrets={"ntfy.token": "tk"}, shown=_tags),
     "store ntfy.token",
     'bind ntfy -> "https://ntfy.example.com:443"')
_row("ntfy stored: another token", STORED_NTFY,
     _change(secrets={"ntfy.token": "new"}),
     "move secrets.ntfy.token PASSWORD-another-token",
     "store ntfy.token",
     'bind ntfy -> "https://ntfy.example.com:443"',
     "guess saved:ntfy.token")
_row("ntfy stored: the token cleared", STORED_NTFY,
     _change(secrets={"ntfy.token": ""}, shown=lambda m: {}),
     "remove ntfy.token",
     "remove bound.ntfy")
_row("ntfy stored: the address changed since the page showed it", STORED_NTFY,
     _change(secrets={"ntfy.token": "tk"}, shown=lambda m: _tags(m, ntfy__url="x")),
     "error secrets.ntfy.url STALE",
     "store ntfy.token",
     'bind ntfy -> "https://ntfy.example.com:443"',
     "status 409 STALE")
_row("ntfy not set: the first address", {},
     _change(secrets={"ntfy.url": NTFY}),
     "move secrets.ntfy.url PASSWORD-address",
     "store ntfy.url")
_row("ntfy not set: the first token", {"secrets": {"ntfy": {"url": NTFY}}},
     _change(secrets={"ntfy.token": "tk"}),
     "store ntfy.token",
     'bind ntfy -> "https://ntfy.example.com:443"')
_row("ntfy not set: a token without an address", {},
     _change(secrets={"ntfy.token": "tk"}),
     "store ntfy.token",
     "bind ntfy -> null")
_row("ntfy env: another topic on the same server", ENV_NTFY_ON,
     _change(secrets={"ntfy.url": NTFY_TOPIC}),
     "move secrets.ntfy.url PASSWORD-address",
     "store ntfy.url")
_row("ntfy env: another server", ENV_NTFY_ON,
     _change(secrets={"ntfy.url": NTFY_ELSEWHERE}),
     "warn secrets.ntfy.token HELD-ntfy PENGUMON_NOTIFY_TOKEN",
     "move secrets.ntfy.url PASSWORD-address",
     "store ntfy.url")
_row("ntfy env: the address cleared", ENV_NTFY_ON,
     _change(secrets={"ntfy.url": ""}),
     "remove ntfy.url")
_row("ntfy env: typed the same at its server", ENV_NTFY_ON,
     _change(secrets={"ntfy.token": "tk"}),
     'record env:PENGUMON_NOTIFY_TOKEN -> "https://ntfy.example.com:443" last https://ntfy.example.com:443',
     "confirmed ntfy.token")
_row("ntfy env: typed the same with another server", ENV_NTFY_ON,
     _change(secrets={"ntfy.url": NTFY_ELSEWHERE, "ntfy.token": "tk"}),
     "move secrets.ntfy.url PASSWORD-address",
     "move secrets.ntfy.token PASSWORD-another-server",
     "store ntfy.url",
     'record env:PENGUMON_NOTIFY_TOKEN -> "https://192.0.2.99:443" last https://192.0.2.99:443',
     "confirmed ntfy.token")
_row("ntfy env: typed the same, no record", {**ENV_NTFY_ON, "after": _unbound("sources", f"env:{ENV_NTFY}")},
     _change(secrets={"ntfy.token": "tk"}),
     "move secrets.ntfy.token PASSWORD-another-server",
     'record env:PENGUMON_NOTIFY_TOKEN -> "https://ntfy.example.com:443" last https://ntfy.example.com:443',
     "confirmed ntfy.token")
_row("ntfy env: another value", ENV_NTFY_ON,
     _change(secrets={"ntfy.token": "guess"}),
     "error secrets.ntfy.token NOT-THE-VALUE the environment variable PENGUMON_NOTIFY_TOKEN",
     'bind ntfy -> "https://ntfy.example.com:443"',
     "status 400 -")
_row("ntfy env: locked by wrong guesses", {**ENV_NTFY_ON, "after": _guessed(f"env:{ENV_NTFY}")},
     _change(secrets={"ntfy.token": "tk"}),
     "error secrets.ntfy.token LOCKED",
     'bind ntfy -> "https://ntfy.example.com:443"',
     "status 429 LOCKED")
_row("ntfy env: the address changed since the page showed it", ENV_NTFY_ON,
     _change(secrets={"ntfy.token": "tk"}, shown=lambda m: {}),
     "error secrets.ntfy.url STALE",
     'record env:PENGUMON_NOTIFY_TOKEN -> "https://ntfy.example.com:443" last https://ntfy.example.com:443',
     "confirmed ntfy.token",
     "status 409 STALE")

# device passwords ---------------------------------------------------------------------------------

_row("device stored: moved", STORED_ROUTER,
     _change(lists=lambda m: _devices(m, router={"url": MOVED})),
     "warn lists.devices[1].url REMOVES-device router",
     "move lists.devices[1].url PASSWORD-device router",
     "mark router enter-again last http://192.168.88.1:80",
     "remove devices.router.password",
     "remove devices.router.privacy_password")
_row("device stored: another path on the same server", STORED_ROUTER,
     _change(lists=lambda m: _devices(m, router={"url": "http://192.168.88.1/x"})))
_row("device stored: removed", STORED_ROUTER,
     _change(lists=lambda m: _devices(m, "router")),
     "mark router enter-again last http://192.168.88.1:80",
     "remove devices.router.password",
     "remove devices.router.privacy_password")
_row("device stored: only a privacy password, moved", STORED_PRIVACY,
     _change(lists=lambda m: _devices(m, router={"url": MOVED})),
     "warn lists.devices[1].url REMOVES-device router",
     "move lists.devices[1].url PASSWORD-device router",
     "mark router enter-again last http://192.168.88.1:80",
     "remove devices.router.password",
     "remove devices.router.privacy_password")
_row("device stored: marked enter-again, saved unmoved",
     {**STORED_ROUTER, "after": _bound_to(binding.enter_again(None, "http://192.0.2.1:80"))},
     _change(lists=_devices),
     "warn lists.devices[1].url REMOVES-device router",
     "mark router enter-again last http://192.0.2.1:80",
     "remove devices.router.password",
     "remove devices.router.privacy_password")
_row("device stored: marked enter-again with a fingerprint, saved unmoved",
     {**STORED_ROUTER, "after": _bound_to(binding.enter_again("scrypt:ab12", "http://192.0.2.1:80"))},
     _change(lists=_devices),
     "warn lists.devices[1].url REMOVES-device router",
     "mark router enter-again last http://192.0.2.1:80",
     "remove devices.router.password",
     "remove devices.router.privacy_password")
_row("device stored: marked by an earlier build with its fingerprint as the address",
     {**STORED_ROUTER, "after": _bound_to(binding.enter_again("scrypt:ab12", "scrypt:ab12"))},
     _change(lists=_devices),
     "warn lists.devices[1].url REMOVES-device router",
     "mark router enter-again last None",
     "remove devices.router.password",
     "remove devices.router.privacy_password")
_row("device stored: bound to another place, saved unmoved",
     {**STORED_ROUTER, "after": _bound_to(ROUTER.replace("88.1", "88.9"))},
     _change(lists=_devices),
     "warn lists.devices[1].url REMOVES-device router",
     "mark router enter-again last http://192.168.88.9:80",
     "remove devices.router.password",
     "remove devices.router.privacy_password")
_row("device stored: added back", {"secrets": {"devices": {"gone": {"password": "pw"}}}},
     _change(lists=lambda m: {"devices": _devices(m)["devices"] + [{"id": "gone", "driver": "asuswrt", "url": MOVED}]}),
     "warn lists.devices[2].url REMOVES-device gone",
     "move lists.devices[2].url PASSWORD-device gone",
     "mark gone enter-again last None",
     "remove devices.gone.password",
     "remove devices.gone.privacy_password")
_row("device: another one is changed, the password's stays", STORED_ROUTER,
     _change(lists=lambda m: _devices(m, modem={"url": MOVED})))
_row("device: a change that is refused decides nothing about devices", STORED_ROUTER,
     _change(values={"line.down_mbps": -1}, lists=lambda m: _devices(m, router={"url": MOVED})),
     "error values.line.down_mbps ? Enter more than 0")
_row("device env: moved", ENV_ROUTER_ON,
     _change(lists=lambda m: _devices(m, router={"url": MOVED})),
     "warn lists.devices[1].url HELD-device router environment PENGUMON_DEVICE_ROUTER_PASSWORD",
     "move lists.devices[1].url PASSWORD-device router")
_row("device env: moved to a place on record", {
    "environ": {ENV_ROUTER: "pw"},
    "secrets": _record(f"env:{ENV_ROUTER}", ROUTER, ROUTER.replace("192.168.88.1", "192.0.2.66"))},
     _change(lists=lambda m: _devices(m, router={"url": MOVED})),
     "move lists.devices[1].url PASSWORD-device router")
_row("device env: removed", ENV_ROUTER_ON,
     _change(lists=lambda m: _devices(m, "router")),
     "record env:PENGUMON_DEVICE_ROUTER_PASSWORD -> nowhere last http://192.168.88.1:80")
_row("device env: saved unmoved", ENV_ROUTER_ON,
     _change(lists=_devices))
_row("device file: moved", {
    "files": {"pengumon_router_password": "pw"}, "secrets": _record("file:device:pengumon_router_password", ROUTER)},
     _change(lists=lambda m: _devices(m, router={"url": MOVED})),
     "warn lists.devices[1].url HELD-device router pengumon_router_password",
     "move lists.devices[1].url PASSWORD-device router")

# links that every alert and the header carry ------------------------------------------------------

_row("link: a new alert link", {},
     _change(values={"notifications.public_url": "https://192.0.2.99"}),
     "move values.notifications.public_url PASSWORD-alert-link")
_row("link: the same alert link", {"text": OWNER_SHAPED + HOOKS + "  public_url: https://pengumon.example.com\n"},
     _change(values={"notifications.public_url": "https://pengumon.example.com"}))
_row("link: a new header link", {},
     _change(values={"display.grafana_url": "http://192.0.2.99:3000"}),
     "move values.display.grafana_url PASSWORD-header-link")


# the corners a mutation run of the code found missing -----------------------------------------------

_row("header stored: a damaged binding", {**STORED_AB, "after": _damaged("webhooks", "tok")},
     _change(lists=_hooks),
     "error secrets.webhook_header.tok ENTER-AGAIN")
_row("header env: a damaged record", {**ENV_AB, "after": _damaged("sources", TOK_KEY)},
     _change(lists=_hooks),
     f"warn secrets.webhook_header.tok HELD-header tok {ENV_TOK}")
_row("header not set: typed for no webhook", {},
     _change(secrets={TOK: "T"}),
     "warn secrets.webhook_header.tok LEFT-OUT tok Alpha, Beta name",
     "store webhooks.tok",
     "bind webhooks.tok -> []")
_row("header stored: typed while one webhook has no name", STORED_AB,
     _change(lists=lambda m: _hooks(m, b={"name": None}), secrets={TOK: "T"}, targets={TOK: ["a"]}),
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"],["b","http://192.0.2.20/b"]]')
_row("header stored: not typed, a changed webhook's address is not looked at", STORED_AB,
     _change(lists=lambda m: _hooks(m, b={"name": "Beta 2"}), shown=lambda m: {}))
_row("header not set: typed for one webhook, the other was imported without a name", {"text": OWNER_SHAPED + NAMELESS},
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}),
     "warn secrets.webhook_header.tok LEFT-OUT tok webhook-2 names",
     "move secrets.webhook_header.tok PASSWORD-another-webhook",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]')
_row("ntfy env: validation compares nothing", ENV_NTFY_ON,
     _change(secrets={"ntfy.token": "guess"}, compare=False),
     'bind ntfy -> "https://ntfy.example.com:443"')
_row("ntfy stored: bound elsewhere, something else is saved", {**STORED_NTFY, "after": _unbound("ntfy")},
     _change(values={"line.isp_name": "X"}))
_row("ntfy stored: no binding on record, the address cleared", {**STORED_NTFY, "after": _unbound("ntfy")},
     _change(secrets={"ntfy.url": ""}),
     "warn secrets.ntfy.token REMOVES-ntfy",
     "remove ntfy.url",
     "remove ntfy.token",
     "remove bound.ntfy")
_row("device stored: bound to another place, something else is saved",
     {**STORED_ROUTER, "after": _bound_to(ROUTER.replace("88.1", "88.9"))},
     _change(values={"line.isp_name": "X"}))
_row("device env: moved, no record", {"environ": {ENV_ROUTER: "pw"}},
     _change(lists=lambda m: _devices(m, router={"url": MOVED})),
     f"warn lists.devices[1].url HELD-device router environment {ENV_ROUTER}",
     "move lists.devices[1].url PASSWORD-device router")
_row("link: the alert link removed", {"text": OWNER_SHAPED + HOOKS + "  public_url: https://pengumon.example.com\n"},
     _change(values={"notifications.public_url": None}),
     "move values.notifications.public_url PASSWORD-alert-link")

SAVED_LOCKED = {**STORED_A, "password": True, "after": _guessed(f"saved:{TOK}")}
NTFY_LOCKED = {**STORED_NTFY, "password": True, "after": _guessed("saved:ntfy.token")}
for typed, value in (("the same", "T"), ("another value", "U")):  # (the answer is the same: it says nothing of the value)
    _row(f"header stored: locked by wrong guesses, {typed}", SAVED_LOCKED,
         _change(secrets={TOK: value}, targets={TOK: ["a"]}),
         "error secrets.webhook_header.tok LOCKED",
         "warn secrets.webhook_header.tok LEFT-OUT tok Beta names",
         "move secrets.webhook_header.tok PASSWORD-another-value",
         "store webhooks.tok",
         'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]',
         "status 429 LOCKED")
for typed, value in (("the same", "tk"), ("another value", "new")):
    _row(f"ntfy stored: locked by wrong guesses, {typed}", NTFY_LOCKED,
         _change(secrets={"ntfy.token": value}),
         "error secrets.ntfy.token LOCKED",
         "move secrets.ntfy.token PASSWORD-another-token",
         "store ntfy.token",
         'bind ntfy -> "https://ntfy.example.com:443"',
         "status 429 LOCKED")
_row("header stored: locked, but the owner's password came with it", SAVED_LOCKED,
     _change(secrets={TOK: "U"}, targets={TOK: ["a"]}, owner=True),
     "warn secrets.webhook_header.tok LEFT-OUT tok Beta names",
     "move secrets.webhook_header.tok PASSWORD-another-value",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]',
     "guess saved:webhook_header.tok")
_row("header stored: guessed, no password set", {**SAVED_LOCKED, "password": False},
     _change(secrets={TOK: "T"}, targets={TOK: ["a"]}),
     "warn secrets.webhook_header.tok LEFT-OUT tok Beta names",
     "store webhooks.tok",
     'bind webhooks.tok -> [["a","http://192.0.2.10/a"]]')
_row("ntfy stored: validation compares nothing", NTFY_LOCKED,
     _change(secrets={"ntfy.token": "tk"}, compare=False),
     "move secrets.ntfy.token PASSWORD-another-token",
     "store ntfy.token",
     'bind ntfy -> "https://ntfy.example.com:443"')


@pytest.fixture(autouse=True)
def _no_guesses():
    binding.CONFIRM_GUARD.reset()
    yield
    binding.CONFIRM_GUARD.reset()


async def _check(tmp_path, world, change):
    manager = await _manager(tmp_path, **world)
    checked = await manager.validate(change["values"], change["lists"](manager), change["secrets"], change["targets"],
                                     compare=change["compare"], shown=change["shown"](manager), owner=change["owner"])
    return manager, checked


@pytest.mark.parametrize("name", ROWS)
async def test_a_change_and_the_secrets_places(tmp_path, name):
    world, change, expected = ROWS[name]
    manager, checked = await _check(tmp_path, world, change)
    assert _outcome(manager, checked) == expected


# --- the senders and the page agree ------------------------------------------------------------------------------------

def _repointed(slot_path, url):
    """Afterwards an address is another one (secrets.json edited by hand: no save checked it)."""
    def after(manager):
        node = url
        for part in reversed(slot_path):
            node = {part: node}
        manager.secrets.write(node)
    return after


A_MOVED = _repointed(("webhook_urls", "a"), A + "/2")


@pytest.mark.parametrize("world, goes_to, held, last_used", [
    (STORED_A, ["a"], None, None),
    (STORED_AB, ["a", "b"], None, None),
    ({**STORED_AB, "after": A_MOVED}, ["b"], None, None),
    ({**STORED_AB, "after": _unbound("webhooks", "tok")}, [], None, None),
    (ENV_A, ["a"], True, "http://192.0.2.10:80"),
    (ENV_AB, ["a", "b"], False, None),
    ({**ENV_AB, "after": A_MOVED}, ["b"], True, "http://192.0.2.20:80"),
    ({**ENV_AB, "after": _unbound("sources", TOK_KEY)}, [], True, None),
    (FILE_A, ["a"], True, "http://192.0.2.10:80"),
    (FILE_AB, ["a", "b"], False, None),
])
async def test_a_header_secret_is_sent_where_the_page_says(tmp_path, caplog, world, goes_to, held, last_used):
    manager = await _manager(tmp_path, **world)
    sent = [h for h in ("a", "b") if manager.header_secret_for("tok", h, manager.secret_value(f"webhook.{h}.url")) == "T"]
    state = manager.secret_state(TOK)
    assert sent == goes_to
    assert state["sent_to"] == [{"a": "Alpha", "b": "Beta"}[h] for h in goes_to]
    assert (state.get("held"), state.get("last_used")) == (held, last_used)
    assert manager.header_secret_for("tok", "n", A) is None  # a webhook nobody typed it for, at an address it goes to
    assert "is not sent to webhook n" in caplog.text
    assert manager.header_secret_for("tok", None, None) is None


@pytest.mark.parametrize("world, goes, held", [
    (STORED_NTFY, True, None),
    ({**STORED_NTFY, "after": _repointed(("ntfy", "url"), NTFY_TOPIC)}, True, None),
    ({**STORED_NTFY, "after": _repointed(("ntfy", "url"), NTFY_ELSEWHERE)}, False, None),
    ({**STORED_NTFY, "after": _unbound("ntfy")}, False, None),
    (ENV_NTFY_ON, True, False),
    ({**ENV_NTFY_ON, "after": _repointed(("ntfy", "url"), NTFY_TOPIC)}, True, False),
    ({**ENV_NTFY_ON, "after": _repointed(("ntfy", "url"), NTFY_ELSEWHERE)}, False, True),
    ({**ENV_NTFY_ON, "after": _unbound("sources", f"env:{ENV_NTFY}")}, False, True),
    ({"secrets": {"ntfy": {"token": "tk"}}, "after": _unbound("ntfy")}, False, None),
    ({"environ": {ENV_NTFY: "tk"}}, False, False),  # no address: nothing to hold it from
])
async def test_the_ntfy_token_is_sent_where_the_page_says(tmp_path, caplog, world, goes, held):
    manager = await _manager(tmp_path, **world)
    caplog.clear()
    assert manager.ntfy_token_for(manager.secret_value("ntfy.url")) == ("tk" if goes else None)
    advice = "enter it again" if held is None else "type the same token"  # what the log says to do about it
    assert ("The ntfy token is not sent" in caplog.text) is not goes and (advice in caplog.text) is not goes
    assert manager.secret_state("ntfy.token").get("held") is held


async def test_an_address_is_never_held(tmp_path):
    manager = await _manager(tmp_path, environ={"PENGUMON_NOTIFY_URL": NTFY})
    assert manager.secret_state("ntfy.url")["held"] is False


async def test_a_removed_token_is_part_of_what_the_save_changes(tmp_path):
    _, checked = await _check(tmp_path, STORED_NTFY, _change(secrets={"ntfy.url": NTFY_ELSEWHERE}))
    assert checked.slots == {"ntfy.url", "ntfy.token"} and "ntfy.token" in checked.summary


async def test_no_secret_no_answer(tmp_path, caplog):
    manager = await _manager(tmp_path)
    caplog.clear()
    assert manager.ntfy_token_for(NTFY) is None and manager.header_secret_for("tok", "a", A) is None
    assert "not sent" not in caplog.text
    assert manager.secret_state(TOK) == {"set": False, "source": None}


async def test_a_token_stored_without_an_address_goes_nowhere_once_there_is_one(tmp_path):
    manager = await _manager(tmp_path, secrets={"ntfy": {"token": "tk"}, "bound": {"ntfy": "null"}})
    assert manager.ntfy_token_for(NTFY) is None
