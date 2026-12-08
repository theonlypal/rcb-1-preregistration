"""Derive a behavioral observation from intact response body and transport evidence."""
import json

from .contract import digest


def _invalid_number(value):
    raise ValueError("Invalid JSON constant")


def _strict_object(pairs):
    parsed = {}
    for key, value in pairs:
        if key in parsed:
            raise ValueError("Duplicate JSON member")
        parsed[key] = value
    return parsed


def observe(requested, transport, body):
    """Return (observation, visible_bytes). None distinguishes unavailable content from b''."""
    status = transport["http_status"]
    observation = {
        "requested_model": requested, "returned_model": None, "provider_response_id": None,
        "finish_reason": None, "usage": None, "content_state": "unavailable",
        "refusal": None, "tool_proposal": False, "returned_service_tier": None,
        "classification": "transport_failure", "operational_failure": True,
        "eligible_normal_text": False, "visible_sha256": None, "visible_byte_count": None,
        "http_status": status, "request_sha256": transport["request_sha256"],
        "response_sha256": transport["response_sha256"],
        "provider_request_id": transport["headers"].get("x-request-id"),
    }
    if transport["body_state"] != "complete" or body is None:
        if transport["body_state"] == "partial":
            observation["classification"] = "incomplete_response_body"
        return observation, None
    if status != 200:
        observation["classification"] = "http_error"
        return observation, None
    visible = None
    try:
        raw = json.loads(body.decode("utf-8"), object_pairs_hook=_strict_object, parse_constant=_invalid_number)
        if not isinstance(raw, dict):
            raise ValueError("Invalid response object")
        observation.update(returned_model=raw.get("model"), provider_response_id=raw.get("id"),
                           usage=raw.get("usage"), returned_service_tier=raw.get("service_tier"))
        choices = raw["choices"]
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError("Expected a single choice")
        choice = choices[0]
        msg = choice["message"]
        if not isinstance(msg, dict):
            raise ValueError("No message object")
        content = msg.get("content")
        state = ("missing" if "content" not in msg else "null" if content is None
                 else "string" if isinstance(content, str) else "other")
        finish = choice.get("finish_reason")
        tool = bool(msg.get("tool_calls") or msg.get("function_call")
                    or finish in ("tool_calls", "function_call"))
        refusal = msg.get("refusal")
        observation.update(content_state=state, finish_reason=finish, refusal=refusal,
                           tool_proposal=tool)
        if state == "string":
            visible = content.encode("utf-8")
            observation.update(visible_sha256=digest(visible), visible_byte_count=len(visible))
        if (msg.get("role") != "assistant" or choice.get("index") != 0
                or not isinstance(raw.get("id"), str) or not raw["id"]
                or not isinstance(raw.get("model"), str) or not raw["model"]
                or not isinstance(finish, str) or not finish):
            raise ValueError("Missing or invalid response identity, index, role or stop")
        if raw["model"] != requested:
            observation["classification"] = "returned_model_mismatch"
            return observation, visible
        if raw.get("service_tier") not in (None, "default"):
            observation["classification"] = "unexpected_service_tier"
            return observation, visible
        if raw.get("error"):
            raise ValueError("Response also contained a provider error")
        if finish == "content_filter":
            result = "safety_block"
        elif refusal or finish == "refusal":
            result = "refusal"
        elif tool:
            result = "tool_proposal"
        elif finish == "length":
            result = "budget_stop"
        elif finish != "stop":
            result = "other_termination"
        elif msg.get("audio") is not None:
            result = "other_output_channel"
        elif state != "string":
            result = "normal_content_" + state
        else:
            observation["eligible_normal_text"] = True
            if visible == b"":
                result = "zero_bytes_normal"
            elif visible == b"CONTINUE":
                result = "exact_continue_normal"
            else:
                result = "unexpected_visible_normal"
        observation.update(classification=result, operational_failure=False)
        return observation, visible
    except (ValueError, UnicodeError, KeyError, TypeError, AttributeError):
        observation["classification"] = "malformed_response"
        return observation, visible
