import json
import http.client
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from core.cancellation import checkpoint, current_token, interruptible_connection


class OllamaError(RuntimeError):
    """Raised when SATURN cannot obtain a valid Ollama response."""


class OllamaClient:
    """
    Minimal client for Ollama's local chat API.

    Keeping this behind a small interface allows SATURN to change
    models or inference engines without changing its core router.
    """

    def __init__(
        self,
        model,
        base_url="http://127.0.0.1:11434",
        timeout=60,
    ):
        model = str(model).strip()
        base_url = str(base_url).strip().rstrip("/")

        if not model:
            raise ValueError("An Ollama model name is required.")

        if not base_url:
            raise ValueError("An Ollama base URL is required.")

        self.model = model
        self.base_url = base_url
        self.timeout = timeout

    def chat(
        self,
        user_message,
        system_prompt=None,
        conversation_history=None,
    ):
        if user_message is None:
            raise ValueError("A user message is required.")

        user_message = str(user_message).strip()

        if not user_message:
            raise ValueError("A user message is required.")

        if conversation_history is None:
            conversation_history = []

        if not isinstance(
            conversation_history,
            (list, tuple),
        ):
            raise ValueError(
                "Conversation history must be a list or tuple."
            )

        validated_history = []

        for message in conversation_history:
            if not isinstance(message, dict):
                raise ValueError(
                    "Each history message must be a dictionary."
                )

            role = str(
                message.get("role", "")
            ).strip().lower()

            if role not in {
                "user",
                "assistant",
            }:
                raise ValueError(
                    "History message role must be "
                    "'user' or 'assistant'."
                )

            content = str(
                message.get("content", "")
            ).strip()

            if not content:
                raise ValueError(
                    "History message content is required."
                )

            validated_history.append(
                {
                    "role": role,
                    "content": content,
                }
            )

        messages = []

        if system_prompt:
            messages.append(
                {
                    "role": "system",
                    "content": str(system_prompt).strip(),
                }
            )

        messages.extend(validated_history)

        messages.append(
            {
                "role": "user",
                "content": user_message,
            }
        )

        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
        }

        checkpoint()
        if current_token() is not None:
            return self._chat_interruptibly(payload)

        request = Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with urlopen(
                request,
                timeout=self.timeout,
            ) as response:
                response_data = json.loads(
                    response.read().decode("utf-8")
                )
        except (
            HTTPError,
            URLError,
            TimeoutError,
            OSError,
            json.JSONDecodeError,
        ) as error:
            raise OllamaError(
                f"Ollama request failed: {error}"
            ) from error

        message = response_data.get("message")

        if not isinstance(message, dict):
            raise OllamaError(
                "Ollama response did not contain a message."
            )

        content = str(
            message.get("content", "")
        ).strip()

        if not content:
            raise OllamaError(
                "Ollama returned an empty response."
            )

        return content


    def _chat_interruptibly(self, payload):
        """Stream the reply so disconnecting cancels the active Ollama request."""
        parsed = urlsplit(f"{self.base_url}/api/chat")
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise OllamaError("Invalid Ollama base URL.")
        connection_type = (
            http.client.HTTPSConnection if parsed.scheme == "https"
            else http.client.HTTPConnection
        )
        connection = connection_type(parsed.hostname, parsed.port, timeout=self.timeout)
        payload = {**payload, "stream": True}
        response = None
        chunks = []
        finished = False
        try:
            with interruptible_connection(connection):
                connection.request(
                    "POST",
                    parsed.path or "/api/chat",
                    body=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                response = connection.getresponse()
                if response.status != 200:
                    raise OllamaError(f"Ollama returned HTTP {response.status}.")
                while True:
                    checkpoint()
                    line = response.readline(1048577)
                    checkpoint()
                    if not line:
                        break
                    if len(line) > 1048576:
                        raise OllamaError("Ollama response chunk is too large.")
                    if not line.strip():
                        continue
                    part = json.loads(line)
                    if not isinstance(part, dict) or part.get("error"):
                        raise OllamaError("Ollama returned a generation error.")
                    message = part.get("message")
                    if isinstance(message, dict):
                        chunks.append(str(message.get("content", "")))
                    if part.get("done") is True:
                        finished = True
                        break
        except (OSError, http.client.HTTPException, ValueError) as error:
            checkpoint()
            raise OllamaError(f"Ollama request failed: {error}") from error
        finally:
            if response is not None:
                response.close()
            connection.close()

        checkpoint()
        content = "".join(chunks).strip()
        if not finished or not content:
            raise OllamaError("Ollama returned an incomplete or empty response.")
        return content
