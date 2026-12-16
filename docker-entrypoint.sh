#!/bin/sh
set -e

if [ "$#" -eq 0 ]; then
    exec python main.py
fi

case "$1" in
    main.py|--*)
        exec python "$@"
        ;;
    *.py)
        exec python "$@"
        ;;
    *)
        exec "$@"
        ;;
esac
