"""App Service entry point: put the bundled dependencies on sys.path, then start the HTTP transport.

Startup command: python /home/site/wwwroot/app_entry.py
"""
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(here, "site"), here]

from nexthink_mcp.server import main  # noqa: E402

sys.argv = [
    sys.argv[0], "--transport", "http", "--host", "0.0.0.0",
    "--port", os.environ.get("PORT", "8000"), "--disable-get-stream",
]
main()
