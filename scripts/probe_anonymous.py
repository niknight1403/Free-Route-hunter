"""One real anonymous provider test with no secrets or user/project data."""
import argparse
import json

from unified_router import BASES, http_json, valid_completion

MODELS = {'kilo': 'kilo-auto/free', 'ovh': 'gpt-oss-20b'}


def probe(provider):
    model = MODELS[provider]
    payload = {'model': model, 'messages': [{'role': 'user', 'content': 'Reply with a short greeting.'}],
               'max_tokens': 64, 'stream': False}
    status, reply, _ = http_json(BASES[provider] + '/chat/completions', payload, '', 30)
    verified = status == 200 and valid_completion(reply, payload)
    return {'provider': provider, 'model': model, 'httpStatus': status,
            'inferenceVerified': verified, 'credentialsSent': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--provider', choices=sorted(MODELS), required=True)
    result = probe(parser.parse_args().provider)
    print(json.dumps(result))
    return 0 if result['inferenceVerified'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
