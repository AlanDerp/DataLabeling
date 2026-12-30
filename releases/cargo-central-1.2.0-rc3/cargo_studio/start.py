import sys

if __name__ == '__main__':
    if sys.argv[1:2] == ['--review-server']:
        del sys.argv[1]
        from cargo_studio.review_server import main
    else:
        from cargo_studio.app import main
    raise SystemExit(main())
