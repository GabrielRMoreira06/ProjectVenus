"""
ChatHistory.py

In-memory record of this session's conversation, for PanelWindow's
History tab. Deliberately NOT persisted to disk — restart the backend
and it's gone. If that ever needs to change, this is the one place to
add a file-backed store; nothing else should know or care.

Only the last MAX_STORED_MESSAGES are kept. `image`, when provided, is
stored as a downscaled copy (THUMBNAIL_SIZE) — the panel only ever
shows a small thumbnail, so the full-size original isn't held here.
This only covers the USER's side of the conversation (an image pasted
into the input window); Venus/monitor images go through the separate
SHOWIMAGE file-serving pipeline in Server.py and aren't logged here.

Subscribers (PanelWindow, IgnoreTracker, MeetUserTracker) are called
for every message regardless of the cap.

Thread safety matters here: add() is called from Flask request
threads and from Orchestrator's worker thread (via queue_response /
process_question in Server.py), while PanelWindow reads/subscribes
from the Qt main thread.
"""

from collections import deque
from datetime import datetime
import threading

MAX_STORED_MESSAGES = 100
THUMBNAIL_SIZE = (400, 300)


class ChatHistory:

    def __init__(self):
        self._lock = threading.Lock()
        self._messages = deque(maxlen=MAX_STORED_MESSAGES)
        self._listeners = []

    def add(self, role, text, image=None):
        if not text and image is None:
            return

        if image is not None:
            image = image.copy()
            image.thumbnail(THUMBNAIL_SIZE)

        message = {
            "role": role,
            "text": text or "",
            "timestamp": datetime.now().strftime("%H:%M"),
            "image": image,
        }

        with self._lock:
            self._messages.append(message)
            listeners = list(self._listeners)

        for listener in listeners:
            listener(message)

    def get_all(self):
        with self._lock:
            return list(self._messages)

    def subscribe(self, listener):
        """
        Registers a callable invoked with each new message dict as it's
        added. PanelWindow uses this to append bubbles live rather than
        polling. No unsubscribe path — exactly one PanelWindow exists
        for the process lifetime.
        """
        with self._lock:
            self._listeners.append(listener)


# Shared instance, same pattern as `mood` and `worker` elsewhere.
chat_history = ChatHistory()