import argparse

import uvicorn

from .app import create_app

parser = argparse.ArgumentParser(description="Run Tavreniq or refresh its completed-session signals.")
parser.add_argument("command", choices=["serve", "update-signals"], nargs="?", default="serve")
parser.add_argument("--port", type=int, default=8000)
args = parser.parse_args()

if args.command == "update-signals":
    app = create_app()
    try:
        for signal in app.state.refresh_signals().values():
            print(signal["symbol"], signal["action"], signal["status"], signal["generated_at"])
    finally:
        app.state.market.pool.shutdown(wait=True)
else:
    uvicorn.run("backend.app:create_app", factory=True, host="127.0.0.1", port=args.port)
