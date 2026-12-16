"""Standalone structured recommendations with one frozen classifier."""
import argparse
import json
import sys
import webbrowser
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from pipe_matcher.batch import read_requests, process_requests
from pipe_matcher.export import export_results
from pipe_matcher.structured_matcher import StructuredMatcher

ROOT = Path(__file__).resolve().parent


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--serve', action='store_true')
    mode.add_argument('--text')
    mode.add_argument('--input', type=Path)
    p.add_argument('--output', type=Path)
    p.add_argument('--column'); p.add_argument('--sheet'); p.add_argument('--header-row', type=int)
    p.add_argument('--top-k', type=int); p.add_argument('--port', type=int)
    p.add_argument('--no-auto', action='store_true', help='Disable automatic selection for this run.')
    p.add_argument('--no-browser', action='store_true', help='Do not open a browser automatically.')
    args = p.parse_args()
    if args.input and not args.output: p.error('--input requires --output')
    started = time.perf_counter(); matcher = StructuredMatcher(ROOT, auto_acceptance=False if args.no_auto else None)
    top_k = args.top_k if args.top_k is not None else matcher.config.get('top_k', 5)
    if not 1 <= top_k <= 20: p.error('--top-k must be between 1 and 20')
    if args.serve:
        from pipe_matcher.web import Application, LocalServer
        port = args.port if args.port is not None else matcher.config.get('port', 8766)
        if not 0 <= port <= 65535: p.error('Invalid port')
        cache = ROOT / '.cache/final-ui'; cache.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='session-', dir=cache) as session:
            app = Application(matcher, session, matcher.model_sha256, 5, top_k, time.perf_counter()-started)
            try:
                with LocalServer(('127.0.0.1', port), app, ROOT / 'web') as server:
                    print(f'Подбор замен structured_v1: http://127.0.0.1:{server.server_port}', flush=True)
                    print('Источники: 357 train-заявок. Автовыбор: '+('включён' if matcher.automatic_acceptance_enabled else 'отключён'), flush=True)
                    if not args.no_browser:
                        webbrowser.open(f'http://127.0.0.1:{server.server_port}')
                    try: server.serve_forever()
                    except KeyboardInterrupt: pass
            finally: app.close()
    elif args.text is not None:
        print(json.dumps(matcher.match(args.text, top_k), ensure_ascii=False, indent=2))
    else:
        rows = read_requests(args.input, column=args.column, sheet=args.sheet, header_row=args.header_row)
        results, summary = process_requests(matcher, rows, top_k)
        summary.update({'backend': matcher.backend, 'release': 'structured_v1', 'history_scope': 'train',
            'source_groups': len(matcher.train), 'training': False,
            'automatic_acceptance_enabled': matcher.automatic_acceptance_enabled, 'model_sha256': matcher.model_sha256})
        export_results(args.output, results, summary, started)
        print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    if len(sys.argv) == 1: sys.argv.append('--serve')
    main()
