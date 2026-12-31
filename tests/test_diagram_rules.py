"""Each drawing rule is broken once. The checker reads the serialized file, not the layout code."""
import json
import unittest
import xml.etree.ElementTree as ET

from iac_agent.diagram import diagram
from iac_agent.diagram_rules import facts, layout
from iac_agent.hcl import load_hcl
from iac_agent.terraform import PUBLIC_ACCESS_FLAGS, ref
from iac_agent.websites.terraform import render

WEB = dict(application='Nginx website', region='ap-southeast-1', instance_type='t3.small',
           delivery='container', image='nginx:stable', port=80)
SERVER, NET, SUBNET, GATEWAY = 'aws_instance.app', 'aws_vpc.app', 'aws_subnet.public', 'aws_internet_gateway.app'


class DiagramRules(unittest.TestCase):
    def setUp(self):
        self.doc = load_hcl(render(WEB))
        self.doc['resource']['aws_s3_bucket'] = {'files': {'bucket': 'customer-records-archive-2026'}}
        self.graph, self.xml = diagram(self.doc, 'candidate')
        self.assertEqual([], layout(self.xml))

    def broken(self, identifier, style=None, box=None, order=None, **attributes):
        root = ET.fromstring(self.xml)
        cells = root.find('.//root')
        cell = next(c for c in cells if c.get('id') == identifier)
        cell.attrib.update(attributes)
        for old, new in (style or {}).items():
            self.assertIn(old, cell.get('style'))
            cell.set('style', cell.get('style').replace(old, new))
        for key, value in (box or {}).items():
            cell.find('mxGeometry').set(key, str(value))
        if order is not None:
            cells.remove(cell)
            cells.insert(order, cell)
        return ET.tostring(root, encoding='unicode')

    def test_every_rule_is_caught(self):
        for rule, identifier, change in [
            (3, SERVER, dict(style={'mxgraph.aws4.ec2': 'mxgraph.aws4.rds'})),
            (5, SUBNET, dict(parent='region')),
            (5, 'zone:' + SUBNET, dict(box={'height': 200})),
            (6, 'aws_s3_bucket.files', dict(parent=NET)),
            (6, 'internet', dict(box={'x': 400})),
            (7, GATEWAY, dict(box={'x': 40})),
            (8, SUBNET, dict(style={'#7AA116': '#687991'})),
            (8, 'region', dict(style={'dashed=1': 'dashed=0'})),
            (9, SUBNET, dict(box={'y': 2})),
            (10, 'aws_security_group.app', dict(parent=NET)),
            (11, SERVER, dict(box={'width': 48})),
            (12, SERVER, dict(style={'fontFamily=Arial': 'fontFamily=Courier'})),
            (13, NET, dict(value='Mạng riêng')),
            (14, SERVER, dict(style={'verticalLabelPosition=bottom': 'verticalLabelPosition=top'})),
            (14, 'traffic:0:1', dict(style={'entryY=0.5': 'entryY=1'})),
            (15, 'info:' + SERVER + ':0', dict(box={'y': 270})),
            (16, 'traffic:0:0', dict(style={'startArrow=none': 'startArrow=classic'})),
            (19, 'traffic:0:0', dict(value='HTTP 80')),
            (23, 'info:region', dict(parent='1')),
            (25, 'cloud', dict(order=9)),
            (26, 'details', dict(visible='1')),
        ]:
            with self.subTest(rule=rule, cell=identifier):
                found = layout(self.broken(identifier, **change))
                self.assertTrue(any(p.startswith(f'rule {rule}:') for p in found), found)

    def test_standalone_route_label(self):
        root = ET.fromstring(self.xml)
        table = root.find('.//mxCell[@id="aws_route_table.public"]')
        self.assertIn('(1)', table.get('value'))
        self.assertIn('0.0.0.0/0 → Internet gateway', table.get('tooltip'))

    def test_facts(self):
        self.assertEqual([], facts(self.doc, self.graph, self.xml))
        self.assertTrue(facts(self.doc, self.graph, self.broken('traffic:0:1', target='aws_s3_bucket.files')))
        del self.doc['resource']['aws_instance']
        self.assertTrue(facts(self.doc, self.graph, self.xml))

    def test_second_server_is_reached_around_the_first(self):
        rows = self.doc['resource']
        rows['aws_instance']['two'] = json.loads(json.dumps(rows['aws_instance']['app']))
        rows['aws_subnet']['other'] = dict(rows['aws_subnet']['public'], cidr_block='10.0.9.0/24')
        rows['aws_route_table_association']['other'] = dict(
            subnet_id=ref('aws_subnet.other.id'), route_table_id=ref('aws_route_table.public.id'))
        rows['aws_instance']['three'] = dict(rows['aws_instance']['app'], subnet_id=ref('aws_subnet.other.id'))
        graph, xml = diagram(self.doc, 'candidate')
        self.assertEqual({'aws_instance.app', 'aws_instance.two', 'aws_instance.three'},
                         {e['to'] for e in graph['edges'] if e['kind'] == 'traffic'} - {GATEWAY})
        self.assertEqual([], layout(xml))

    def test_private_bucket_shows_who_can_reach_it(self):
        flags = dict.fromkeys(PUBLIC_ACCESS_FLAGS, True)
        doc = dict(provider=dict(aws=dict(region='ap-southeast-1')), resource=dict(
            aws_s3_bucket=dict(app={}), aws_s3_bucket_public_access_block=dict(app=dict(flags, bucket=ref('aws_s3_bucket.app.id')))))
        graph, xml = diagram(doc, 'candidate')
        self.assertEqual([], layout(xml) + facts(doc, graph, xml))
        self.assertIn('People with IAM access', xml)
        self.assertEqual([('visitor', 'aws_s3_bucket.app')], [(e['from'], e['to']) for e in graph['edges']])
        doc['resource']['aws_s3_bucket_public_access_block']['app']['block_public_policy'] = False
        self.assertNotIn('IAM access', diagram(doc, 'candidate')[1])


if __name__ == '__main__':
    unittest.main()
