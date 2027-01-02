#!/usr/bin/env python3
"""Operator-only read-only scanner; safe default is local metadata only."""
import argparse
import json
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from plugins.provider_inventory import ProviderInventory, write_snapshot


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--public-catalog',action='store_true',help='allow public OpenRouter metadata GET, no key')
    parser.add_argument('--account-metadata',action='store_true',help='allow fixed official authenticated GETs only for per-provider METADATA_OPT_IN=true')
    parser.add_argument('--no-local',action='store_true')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--watch-seconds',type=int,default=0,help='0 once, or 60–3600 for regular metadata refresh')
    args=parser.parse_args()
    if args.watch_seconds and not 60<=args.watch_seconds<=3600:
        parser.error('watch interval must be 60–3600 seconds')
    inventory=ProviderInventory()
    while True:
        report=inventory.scan(public_catalog=args.public_catalog,account_metadata=args.account_metadata,local=not args.no_local)
        write_snapshot(args.output,report)
        print(json.dumps({'checkedAt':report['checkedAt'],'states':{r['provider']:r['metadataState'] for r in report['providers']},'inferenceVerified':False}),flush=True)
        if not args.watch_seconds: return
        time.sleep(args.watch_seconds)


if __name__=='__main__':
    main()
