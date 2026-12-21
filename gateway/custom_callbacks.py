"""Student-facing error messages for the course gateway.

LiteLLM's budget refusal names the key and the numbers but not what to do
next. This hook appends the course's next step to the message. Registered
in config.yaml under `callbacks` and mounted next to it by docker-compose.
"""

from fastapi import HTTPException
from litellm.integrations.custom_logger import CustomLogger

GUIDANCE = (
    "This is routine, not an emergency: tell studio staff or post in the "
    "course channel, and we will review your traces and top up the key. "
    "Your spend per session is on your traces page."
)


class CourseErrorMessages(CustomLogger):
    async def async_post_call_failure_hook(
        self,
        request_data,
        original_exception,
        user_api_key_dict=None,
        traceback_str=None,
        **kwargs,
    ):
        msg = str(getattr(original_exception, "message", "") or original_exception)
        if "Budget has been exceeded" not in msg or GUIDANCE in msg:
            return None
        try:
            # Mutating in place keeps LiteLLM's own serialization, so the
            # client still sees type budget_exceeded and code 422.
            original_exception.message = f"{msg} {GUIDANCE}"
            return None
        except AttributeError:
            raise HTTPException(status_code=422, detail=f"{msg} {GUIDANCE}")


course_error_messages = CourseErrorMessages()
