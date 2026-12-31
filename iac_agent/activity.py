"""What each agent did in a run, in order. Rows hold facts and codes only; the app writes the sentences."""
from contextlib import contextmanager
from contextvars import ContextVar
import re
from time import monotonic

MOST_ROWS = 60
MOST_SOURCE = 16000
_active = ContextVar('iac_activity', default=None)


class Activity:
    def __init__(self, publish):
        self.rows, self.publish, self.started = [], publish, monotonic()
        self.source = None

    def add(self, agent, kind, name, status, data):
        if len(self.rows) >= MOST_ROWS:
            return None
        row = dict(id=len(self.rows) + 1, agent=agent, kind=kind, name=name, status=status,
                   at=round((monotonic() - self.started) * 1000), **({'data': data} if data else {}))
        self.rows.append(row)
        self.send()
        return row

    def send(self):
        self.publish({'activity': [dict(row) for row in self.rows], **({'draft_source': self.source} if self.source else {})})


@contextmanager
def recording(publish):
    record = Activity(publish)
    token = _active.set(record)
    try:
        yield record
    finally:
        _active.reset(token)


def note(agent, kind, name, status='done', **data):
    if record := _active.get():
        record.add(agent, kind, name, status, data)


@contextmanager
def step(agent, kind, name, **data):
    """A row that stays "running" until the work ends. The body may add facts or set `status` on the yielded dict."""
    record = _active.get()
    extra = {}
    if not record:
        yield extra
        return
    started = monotonic()
    row = record.add(agent, kind, name, 'running', data)
    try:
        yield extra
    except BaseException:
        extra.setdefault('status', 'failed')
        raise
    finally:
        if row:
            row['status'] = extra.pop('status', 'done')
            row['ms'] = round((monotonic() - started) * 1000)
            if extra:
                row['data'] = {**row.get('data', {}), **extra}
            record.send()


def decisions(document):
    """The choices that can be read from the design itself."""
    found = document.get('resource', {})
    first = lambda kind: next(iter(found.get(kind, {}).values()), {})
    zones = len(first('aws_autoscaling_group').get('vpc_zone_identifier', [])) or len({
        str(s.get('availability_zone')) for s in found.get('aws_subnet', {}).values() if s.get('availability_zone')})
    if found.get('aws_vpc'):
        yield 'network', dict(zones=max(zones, 1))
    if found.get('aws_lb') and first('aws_lb').get('internal') is not True:
        yield 'entry', {}
    if group := first('aws_autoscaling_group'):
        yield 'servers', dict(low=group['min_size'], high=group['max_size'], size=first('aws_launch_template').get('instance_type'))
    elif server := first('aws_instance'):
        count = server.get('count', 1)
        yield 'servers', dict(low=count if isinstance(count, int) else 1, high=count if isinstance(count, int) else 1,
                              size=server.get('instance_type'))
    if database := first('aws_db_instance'):
        yield 'database', dict(standby=bool(database.get('multi_az')), open=bool(database.get('publicly_accessible')))
    if found.get('aws_s3_bucket'):
        yield 'bucket', dict(open=not found.get('aws_s3_bucket_public_access_block'))
    for kind, code in (('aws_sqs_queue', 'queue'), ('aws_cloudfront_distribution', 'cdn'), ('aws_ecs_service', 'containers'),
                       ('aws_lambda_function', 'function'), ('aws_sagemaker_pipeline', 'training')):
        if found.get(kind):
            yield code, {}


def candidate(document, source):
    """Planner choices once, then one Writer row for every version of the code."""
    record = _active.get()
    if not record:
        return
    if document and not any(row['kind'] == 'reason' and row['agent'] == 'Planner' for row in record.rows):
        for name, data in decisions(document):
            note('Planner', 'reason', name, **data)
    record.source = source[:MOST_SOURCE]
    note('Writer', 'code', 'main.tf', lines=source.count('\n'), resources=len(re.findall(r'^resource "', source, re.M)))

