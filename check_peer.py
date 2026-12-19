"""Test mutual TLS with the approved, probe-only storage peer. Never send app data."""
import os
import sys

from storage_boundary import call, mode, Unavailable


def main():
    try:
        if mode() != 'remote' or 'GUMINAI_SQLITE_PATH' in os.environ:
            return 1
        if call('probe', {}) != {'protocol': 'guminai-storage-v1', 'access': 'probe'}:
            return 1
    except Unavailable:
        return 1
    print('Authenticated probe-only storage link confirmed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
