"""Per-query cooperative cancellation and interruptible HTTP transports."""

import contextvars
import socket
import threading
from contextlib import contextmanager


class QueryCancelled(RuntimeError):
    """The user explicitly cancelled the current read-only request."""


class CancellationToken:
    def __init__(self):
        self.event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks = set()

    def cancel(self):
        with self._lock:
            if self.event.is_set():
                return
            self.event.set()
            callbacks = tuple(self._callbacks)
        for callback in callbacks:
            try:
                callback()
            except Exception:
                # A connection may have closed just before cancellation.
                pass

    def checkpoint(self):
        if self.event.is_set():
            raise QueryCancelled("Request cancelled.")

    @contextmanager
    def interrupt_with(self, callback):
        with self._lock:
            self.checkpoint()
            self._callbacks.add(callback)
        try:
            yield
        finally:
            with self._lock:
                self._callbacks.discard(callback)


_current = contextvars.ContextVar("saturn_cancellation", default=None)


@contextmanager
def cancellation_scope(token):
    reset = _current.set(token)
    try:
        yield
    finally:
        _current.reset(reset)


def current_token():
    return _current.get()


def checkpoint():
    token = current_token()
    if token is not None:
        token.checkpoint()


def cancelled_result():
    return {
        "success": True,
        "domain": "control",
        "response": "Okay, I stopped that request.",
        "data": {"action": "request_cancelled"},
    }


@contextmanager
def interruptible_connection(connection):
    """Abort a blocked HTTP read by shutting down its own socket.

    Retain the connected socket even for Connection: close responses.
    The request thread closes the connection and response in its normal
    cleanup path. DNS/connect/TLS setup still uses the configured timeout;
    a cancellation is checked immediately before and after connect.
    """
    token = current_token()
    if token is None:
        yield
        return

    token.checkpoint()
    original_connect = connection.connect
    sockets = []
    lock = threading.Lock()

    def abort():
        with lock:
            active = [*sockets, getattr(connection, "sock", None)]
        for sock in active:
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def connect():
        token.checkpoint()
        original_connect()
        with lock:
            sockets.append(connection.sock)
        if token.event.is_set():
            abort()
            token.checkpoint()

    connection.connect = connect
    try:
        with token.interrupt_with(abort):
            try:
                yield
            except Exception:
                token.checkpoint()
                raise
            token.checkpoint()
    finally:
        connection.connect = original_connect
