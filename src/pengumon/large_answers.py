"""What bounds the memory of large answers until the connection layer counts them (pengumon.connections).

* `large_answer_turn`, a dependency of every route whose answer can be megabytes: LARGE_ANSWERS of them are built (read,
  encoded, compressed) at once, the others wait. A turn never lasts until the client has read the answer, so a client that
  does not read keeps nobody waiting, and nobody is refused. (The dossier, the AI pack and the backup have a lock each;
  the first two are small, the backup is sent from a file.)
* `SendAfterApp`, outside the gzip middleware: the last piece of an answer is sent once the app has finished. Until its
  `send` returns, the app keeps the body uncompressed (the Response object does), 7 MB for 0.5 MB sent."""

from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request

from pengumon.state import AppState, get_state


async def large_answer_turn(request: Request, state: Annotated[AppState, Depends(get_state)]):
    async with state.large_answers:
        if await request.is_disconnected():  # gone while it waited: not worth the work, and others wait
            raise HTTPException(status_code=503, detail="The client is gone")
        yield


class SendAfterApp:
    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        last: Any = None

        async def keep_last(message: Any) -> None:
            nonlocal last
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                last = message
            else:
                await send(message)

        await self.app(scope, receive, keep_last)
        if last is not None:
            await send(last)
