"""Shared setup for the live tests (a panel that serves the viewer at /maps/ behind a sign-in form).

Set these in the environment (nothing is stored in the repo):
  PANEL_URL        e.g. https://panel.example.com   (the viewer must be at PANEL_URL/maps/)
  PANEL_USER       a user that may open the maps (Refresh needs an admin)
  PANEL_PASSWORD
The panel is expected to have a /login page with #name, #password and a submit button."""
import os
import sys

BASE = os.environ.get("PANEL_URL", "").rstrip("/")
USER, PASSWORD = os.environ.get("PANEL_USER", ""), os.environ.get("PANEL_PASSWORD", "")
if not (BASE and USER and PASSWORD):
    sys.exit("Set PANEL_URL, PANEL_USER and PANEL_PASSWORD (see tests/_live.py).")


def sign_in(page):
    page.goto(BASE + "/login")
    page.fill("#name", USER)
    page.fill("#password", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(lambda u: "/login" not in u, timeout=15000)
