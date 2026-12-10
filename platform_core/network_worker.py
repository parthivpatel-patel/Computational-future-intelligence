"""Internal subprocess entry point. No database access or provider credentials."""
import json
import sys

from .ingestion import RetryableProviderError
from .transport import Endpoint, HTTPSGet, Throttled, TransportDenied

# A bounded, trusted parent supplies this configuration via stdin.
MAX_CONFIG_BYTES = 8192
MAX_BODY_BYTES = 16 * 1024 * 1024


def main():
    try:
        raw = sys.stdin.buffer.read(MAX_CONFIG_BYTES + 1)
        if len(raw) > MAX_CONFIG_BYTES:
            return 70
        config = json.loads(raw)
        endpoint = Endpoint(config["host"], config["path"])
        size = config["max_bytes"]
        if type(size) is not int or not 1 <= size <= MAX_BODY_BYTES:
            return 70
        transport = HTTPSGet([endpoint], user_agent=config["user_agent"],
                             timeout=config["socket_timeout"],
                             response_budget=config["response_budget"])
        try:
            if "plan" in config:
                from .authenticated import Plan, authenticated_get
                plan = Plan.from_key(config["plan"])
                if plan.endpoint != endpoint:
                    return 70
                data = authenticated_get(transport, plan, max_bytes=size)
            else:
                data = transport.get(endpoint, max_bytes=size)
        except Throttled:
            sys.stdout.buffer.write(b"T")
        except TransportDenied:
            sys.stdout.buffer.write(b"D")
        except RetryableProviderError:
            sys.stdout.buffer.write(b"R")
        else:
            sys.stdout.buffer.write(b"S" + data)
        sys.stdout.buffer.flush()
        return 0
    except Exception:
        # Unexpected faults must not be mistaken for retryable network errors.
        # Never expose internal exception text or the configured contact.
        return 70


if __name__ == "__main__":
    sys.exit(main())
