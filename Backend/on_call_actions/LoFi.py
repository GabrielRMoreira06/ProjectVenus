"""
LoFi.py

Opens a 24/7 lo-fi stream on YouTube Music in the user's default
browser. Registered as the LOFI on-call action (see
on_call_actions/__init__.py).

Same minimal shape as keyboard_control(): no internal threading, and
returns None on success since there's nothing worth telling Gemini.
"""

import webbrowser

LOFI_URL = "https://music.youtube.com/watch?v=ZcCrxy_B4fg"


def lofi(result):
    try:
        webbrowser.open(LOFI_URL)
    except Exception as error:
        return f"Failed to open the lo-fi stream: {error}"

    return None
