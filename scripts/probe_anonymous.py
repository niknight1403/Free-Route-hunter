"""One real anonymous provider test with no secrets or user/project data."""
import argparse
import json

from unified_router import BASES, http_json, valid_completion, _retry_after

MODELS = {'kilo': 'kilo-auto/free', 'ovh': 'gpt-oss-20b'}


def response_shape(reply):
    """Report only bounded structural metadata; never provider text or raw errors."""
    data = reply if isinstance(reply, dict) else {}
    choices = data.get('choices')
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    msg = choice.get('message')
    msg = msg if isinstance(msg, dict) else {}
    finish = choice.get('finish_reason')
    return {'choiceCount': len(choices) if isinstance(choices, list) else None,
            'finishReason': finish if finish in ('stop', 'length', 'tool_calls', 'content_filter', 'error') else None,
            'hasText': isinstance(msg.get('content'), str) and bool(msg['content'].strip()),
            'hasReasoning': any(isinstance(msg.get(k), str) and bool(msg[k].strip())
                                for k in ('reasoning', 'reasoning_content')),
            'hasError': bool(data.get('error'))}


def probe(provider, *, transport=None):
    model = MODELS[provider]
    payload = {'model': model, 'messages': [{'role': 'user', 'content': 'Reply with a short greeting.'}],
               'max_tokens': 256 if provider == 'kilo' else 64, 'stream': False}
    status, reply, retry = (transport or http_json)(BASES[provider] + '/chat/completions', payload, '', 30)
    verified = status == 200 and valid_completion(reply, payload)
    return {'provider': provider, 'model': model, 'httpStatus': status,
            'inferenceVerified': verified, 'credentialsSent': False, 'responseShape': response_shape(reply),
            'retryAfterSeconds': _retry_after(retry)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--provider', choices=sorted(MODELS), required=True)
    result = probe(parser.parse_args().provider)
    print(json.dumps(result))
    return 0 if result['inferenceVerified'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
