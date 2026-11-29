"""The preview component: builds the job store for the outage-rules preview (settings/rules_preview.py) and kills a running
replay at shutdown."""

from pengumon.components import Component, Context
from pengumon.settings.rules_preview import PreviewJobs


async def register(ctx: Context) -> Component:
    jobs = PreviewJobs()
    ctx.state.preview = jobs
    return Component("settings.preview", stop=jobs.aclose)
