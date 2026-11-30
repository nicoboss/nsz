#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# This is needed as multiprocessing shouldn't include nsz
# as it won't be able to obtain __main__.__file__ and so crash inside Keys.py
if __name__ == "__main__":
    import sys
    import pathlib
    from traceback import print_exc

    if sys.hexversion < 0x03070000:
        raise ImportError(
            "NSZ requires at least Python 3.7!\nCurrent python version is "
            + sys.version
        )
    import multiprocessing

    multiprocessing.freeze_support()
    try:
        import nsz
    except ImportError:
        path = pathlib.Path(__file__).resolve().parent.absolute()
        sys.path.append(str(path))
        import nsz
    try:
        nsz.main()
    except Exception as e:
        print_exc()
        sys.exit(1)
