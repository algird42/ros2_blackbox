"""Optional integration with the Network Doctor local JSON command."""

import json
import subprocess
from time import time_ns

COMMAND = ('ros2', 'netdoctor', 'local', '--json')
TIMEOUT = 8


def validate(data):
    if not isinstance(data, dict) or data.get('addresses_visible') is not False:
        raise ValueError('Expected address-hidden output')
    for key in ('rmw', 'domain_id', 'discovery_range'):
        if not isinstance(data.get(key), str):
            raise ValueError('Invalid ROS configuration')
    links = data.get('interfaces_up')
    if links is not None and (not isinstance(links, list)
                              or not all(isinstance(name, str) for name in links)):
        raise ValueError('Invalid interfaces')
    findings = data.get('findings')
    if not isinstance(findings, list) or not all(
            isinstance(row, dict) and all(isinstance(row.get(k), str)
                                          for k in ('level', 'code', 'message'))
            for row in findings):
        raise ValueError('Invalid findings')


def collect():
    started = time_ns()
    try:
        proc = subprocess.run(COMMAND, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=TIMEOUT, check=False)
        # Network Doctor returns 1 for valid snapshots containing FAIL findings.
        if proc.returncode not in (0, 1):
            return dict(started_ns=started, status='unavailable')
        data = json.loads(proc.stdout)
        validate(data)
        if proc.returncode == 1 and not any(f['level'] == 'FAIL' for f in data['findings']):
            raise ValueError('Command failed')
        return dict(started_ns=started, status='ok', snapshot=data)
    except subprocess.TimeoutExpired:
        status = 'timeout'
    except OSError:
        status = 'unavailable'
    except (ValueError, RecursionError):
        status = 'invalid response'
    return dict(started_ns=started, status=status)
