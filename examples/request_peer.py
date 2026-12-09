"""Inspect a direct connection locally with Dexpot 0.11.0 or newer."""

import os
from typing import Annotated

from dexpot import Dex, Query, Request

app = Dex()


@app.get("/peer")
def peer(request: Request):
    # This local diagnostic is not a user identifier or an authorization check.
    return {"peer": request.peer}


@app.get("/double")
def double(n: Annotated[int, Query("n")]):
    return {"doubled": n * 2}


if __name__ == "__main__":
    app.serve("127.0.0.1", int(os.environ.get("DEXPOT_EXAMPLE_PORT", "8000")))
