import os

import uvicorn

from app.main import from_environment, port

address = os.environ.get("HOST") or "127.0.0.1"
print(f"The server listens on http://{address}:{port()}", flush=True)
# No access log: an address of a sign-in has a code in it.
uvicorn.run(from_environment(), host=address, port=port(), access_log=False, log_level="warning")
