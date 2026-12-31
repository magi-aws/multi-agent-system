"""Check the published graph independently, using Terraform references."""
from ipaddress import IPv4Network
from itertools import combinations
import json
import unittest
import xml.etree.ElementTree as ET

import yaml

from iac_agent.blueprint import build
from iac_agent.diagram import diagram
from iac_agent.diagram_rules import facts, layout, read
from iac_agent.hcl import load_hcl
from iac_agent.network_request import network, requested
from iac_agent.providers import AgentError


class NetworkTests(unittest.TestCase):
    def test_scaling(self):
        for low, high, title in [(1, 1, '1'), (2, 2, '2'), (2, 6, '2–6'), (3, 3, '3'), (1, 4, '1–4'), (3, 10, '3–10')]:
            with self.subTest(title=title):
                request = (f'{low} private EC2 auto scaling {low} to {high} public ALB 2 zones in Tokyo '
                           'RDS PostgreSQL private S3 uploads SQS queue')
                files = build(network(request, [], False))['files']
                doc = load_hcl(files['main.tf'])
                r = doc['resource']
                self.assertFalse({'aws_instance', 'aws_lb_target_group_attachment'} & r.keys())
                group, = r['aws_autoscaling_group'].values()
                self.assertEqual((low, low, high), tuple(group[k] for k in ('min_size', 'desired_capacity', 'max_size')))
                self.assertEqual(['${aws_subnet.private_1.id}', '${aws_subnet.private_2.id}'], group['vpc_zone_identifier'])
                self.assertEqual('EC2', group['health_check_type'])
                self.assertEqual(['${aws_lb_target_group.pool.arn}'], group['target_group_arns'])
                self.assertEqual(0 if low == 1 else 50, group['instance_refresh']['preferences']['min_healthy_percentage'])
                template, = r['aws_launch_template'].values()
                self.assertEqual(['${aws_security_group.outbound.id}'], template['network_interfaces']['security_groups'])
                self.assertEqual('required', template['metadata_options']['http_tokens'])
                self.assertEqual('${aws_iam_instance_profile.app_profile.name}', template['iam_instance_profile']['name'])
                self.assertEqual({'uploads', 'jobs'}, set(r['aws_vpc_endpoint']))
                self.assertIn('${aws_s3_bucket.uploads.arn}/*', r['aws_iam_role_policy']['server_1']['policy'])
                self.assertIn('${aws_sqs_queue.jobs.arn}', r['aws_iam_role_policy']['server_1']['policy'])
                self.assertTrue(any(rule.get('source_security_group_id') == '${aws_security_group.outbound.id}'
                                    and rule['from_port'] == 443 for rule in r['aws_security_group_rule'].values()))
                self.assertEqual(high > low, 'aws_autoscaling_policy' in r)
                if high > low:
                    policy, = r['aws_autoscaling_policy'].values()
                    self.assertEqual('TargetTrackingScaling', policy['policy_type'])
                    self.assertEqual(dict(target_value=50, predefined_metric_specification=dict(
                        predefined_metric_type='ASGAverageCPUUtilization')), policy['target_tracking_configuration'])
                cloud = yaml.safe_load(files['template.yaml'])['Resources']
                types = {v['Type'] for v in cloud.values()}
                self.assertTrue({'AWS::EC2::LaunchTemplate', 'AWS::AutoScaling::AutoScalingGroup'} <= types)
                self.assertEqual(high > low, 'AWS::AutoScaling::ScalingPolicy' in types)
                xml = files['architecture.drawio']
                self.assertIn('value="Auto Scaling group: ' + title + '"', xml)
                self.assertEqual(low == 1, read(xml).get('aws_subnet.private_2', dict(parent='details'))['parent'] == 'details')
                self.assertTrue(layout(xml.replace('strokeColor=#ED7100', 'strokeColor=#ED7101')))
                self.assertEqual(min(low, 2), xml.count('resIcon=mxgraph.aws4.ec2;'))
                self.assertEqual([], layout(xml))
                self.assertEqual([], facts(doc, json.loads(files['graph.json']), xml))
                lines = json.loads(files['monthly-cost.json'])['lines']
                self.assertEqual([730 * low, 20 * low], [l['amount'] for l in lines if l['address'].startswith('aws_autoscaling_group.')])

    def test_scaling_is_explicit(self):
        plain = '2 private EC2 public ALB 2 zones in Tokyo'
        resources = load_hcl(build(network(plain, [], False))['files']['main.tf'])['resource']
        self.assertEqual(2, len(resources['aws_instance']))
        self.assertEqual(2, len(resources['aws_lb_target_group_attachment']))
        self.assertNotIn('aws_autoscaling_group', resources)
        for request in [plain + ' auto scaling 1 to 1', plain + ' auto scaling 2 to 11',
                        '2 private EC2 auto scaling 2 to 6', plain.replace('public', 'internal') + ' auto scaling 2 to 2',
                        plain.replace('2 zones', '3 zones') + ' auto scaling 2 to 6']:
            with self.subTest(request=request), self.assertRaises(AgentError):
                network(request, [], False)

    def test_routes_and_placement(self):
        for n in (1, 2, 3):
            with self.subTest(zones=n):
                b = network(f'VPC 10.32.0.0/20 in Tokyo, {n} zones, NAT gateway and {n} private EC2', [], False)
                files = build(b)['files']
                doc = load_hcl(files['main.tf'])
                xml = files['architecture.drawio']
                self.assertEqual([], facts(doc, json.loads(files['graph.json']), xml))
                self.assertEqual([], layout(xml))
                self.assertEqual(n, xml.count('value="Availability Zone:'))
                r = doc['resource']
                subnets = {'${aws_subnet.' + name + '.id}': s for name, s in r['aws_subnet'].items()}
                blocks = [IPv4Network(s['cidr_block']) for s in subnets.values()]
                self.assertTrue(all(b.subnet_of(IPv4Network('10.32.0.0/20')) for b in blocks))
                self.assertFalse(any(a.overlaps(b) for a, b in combinations(blocks, 2)))
                self.assertEqual(2*n, len(subnets))
                self.assertEqual(1, len(r['aws_nat_gateway']))
                nat, = r['aws_nat_gateway'].values()
                self.assertIn('allocation_id', nat)
                routes = {v['route_table_id']: v for v in r['aws_route'].values()}
                public, private = set(), set()
                for a in r['aws_route_table_association'].values():
                    route = routes[a['route_table_id']]
                    self.assertEqual('0.0.0.0/0', route['destination_cidr_block'])
                    if 'gateway_id' in route:
                        self.assertEqual('${aws_internet_gateway.internet.id}', route['gateway_id'])
                        public.add(a['subnet_id'])
                    else:
                        self.assertEqual('${aws_nat_gateway.nat.id}', route['nat_gateway_id'])
                        private.add(a['subnet_id'])
                self.assertIn(nat['subnet_id'], public)
                for tier in (public, private):
                    self.assertEqual({f'${{data.aws_availability_zones.available.names[{i}]}}' for i in range(n)},
                                     {subnets[s]['availability_zone'] for s in tier})
                self.assertEqual(private, {v['subnet_id'] for v in r['aws_instance'].values()})
                rule, = r['aws_security_group_rule'].values()
                self.assertEqual(('egress', 'tcp', 443, 443), tuple(rule[k] for k in ('type', 'protocol', 'from_port', 'to_port')))
                for vm in r['aws_instance'].values():
                    self.assertFalse(vm['associate_public_ip_address'])
                    self.assertEqual([rule['security_group_id']], vm['vpc_security_group_ids'])

    def test_reject_conflicts(self):
        for text in ['2 public subnets 3 private subnets', '4 AZs', '1 AZ 10.0.0.0/28',
                     '1 AZ 10.0.0.0/16 10.0.0.0/24', 'ap-southeast-1a us-east-1b', '2 zones and EKS']:
            with self.subTest(text=text), self.assertRaises(AgentError):
                network('VPC NAT ' + text, [], False)

    def test_web_tier(self):
        for db in (False, True):
            text = 'internal ALB in Tokyo, three EC2 across 2 AZs, port 8080, health check /health'
            files = build(network(text + (' with RDS PostgreSQL' if db else ''), [], False))['files']
            doc = load_hcl(files['main.tf'])
            r = doc['resource']
            xml = files['architecture.drawio']
            self.assertEqual([], facts(doc, json.loads(files['graph.json']), xml))
            self.assertEqual([], layout(xml))
            self.assertEqual(2, xml.count('value="Availability Zone:'))
            self.assertTrue(r['aws_lb']['front']['internal'])
            self.assertNotIn('aws_internet_gateway', r)
            pool = r['aws_lb_target_group']['pool']
            self.assertEqual(8080, pool['port'])
            self.assertEqual('/health', pool['health_check']['path'])
            self.assertEqual(3, len(r['aws_instance']))
            self.assertEqual({'${aws_instance.' + name + '.id}' for name in r['aws_instance']},
                             {a['target_id'] for a in r['aws_lb_target_group_attachment'].values()})
            for rule in r['aws_security_group_rule'].values():
                if rule['from_port'] in (8080, 5432):
                    self.assertIn('source_security_group_id', rule)
            self.assertEqual(db, 'aws_db_instance' in r)
            if db:
                database, = r['aws_db_instance'].values()
                self.assertFalse(database['publicly_accessible'])
                self.assertTrue(database['storage_encrypted'] and database['manage_master_user_password'])
                self.assertEqual(7, database['backup_retention_period'])

    def test_wordings(self):
        # Expected resource counts or the exact words that must stop the design.
        cases = [
            ('VPC 2 zone, mỗi vùng sẵn sàng có một NAT riêng', 'ec2.nat_gateway', 2),
            ('VPC 2 zones a NAT gateway for each availability zone', 'ec2.nat_gateway', 2),
            ('VPC 3 AZ, mỗi AZ đặt 1 NAT gateway', 'ec2.nat_gateway', 3),
            ('VPC 2 zone, NAT gateway trên từng zone', 'ec2.nat_gateway', 2),
            ('VPC NAT 1 AZ', 'ec2.nat_gateway', 1),
            ('VPC NAT hai zone', 'ec2.subnet', 4),
            ('VPC ba zone, NAT gateway dùng chung', 'ec2.nat_gateway', 1),
            ('VPC two NAT gateways', 'ec2.nat_gateway', 2),
            ('VPC hai NAT gateway', 'ec2.nat_gateway', 2),
            ('VPC 3 AZ one NAT per AZ', 'ec2.nat_gateway', 3),
            ('VPC 2 zones NAT gateway in each zone', 'ec2.nat_gateway', 2),
            ('VPC 2 AZ mỗi AZ một NAT', 'ec2.nat_gateway', 2),
            ('VPC 2 zone moi zone mot NAT gateway', 'ec2.nat_gateway', 2),
            ('VPC 3 AZ, một NAT cho mỗi AZ', 'ec2.nat_gateway', 3),
            ('VPC NAT 2 AZ 2 máy EC2', 'ec2.instance', 2),
            ('VPC NAT 2 AZ three private EC2 servers', 'ec2.instance', 3),
            ('VPC NAT 2 AZ mot may chu rieng', 'ec2.instance', 1),
            ('public ALB 2 zones two EC2', 'ec2.instance', 2),
            ('ALB nội bộ, 2 EC2 2 AZ', 'elbv2.load_balancer', 1),
            ('can bang tai cong khai 2 AZ ba EC2', 'ec2.instance', 3),
            ('website ALB 2 EC2 2 AZ', 'ec2.internet_gateway', 1),
            ('ALB cho khách hàng, 2 EC2 2 zone', 'ec2.internet_gateway', 1),
            ('ALB for customers 2 EC2 across two zones', 'ec2.internet_gateway', 1),
            ('2 private EC2 with PostgreSQL 2 zones', 'rds.instance', 1),
            ('2 EC2 riêng và RDS PostgreSQL 2 AZ', 'rds.instance', 1),
            ('EC2 private PostgreSQL khong can ALB 2 zone', 'elbv2.load_balancer', 0),
            ('EC2 RDS without a load balancer 2 AZ', 'elbv2.load_balancer', 0),
            ('ALB 2 EC2', 'network_access', None),
            ('VPC NAT EC2', 'network_zones', None),
        ]
        for request, kind, count in cases:
            with self.subTest(request=request):
                b = network(request, [], True)
                if count is None:
                    self.assertEqual(kind, b['questions'][0]['id'])
                else:
                    self.assertEqual(count, sum(r['type'] == kind for r in b['resources']))

    def test_no_silent_suffix(self):
        phrases = ['MariaDB', 'cài nginx', 'install Docker', 'tự tăng máy khi đông khách',
                   'tu tang may khi dong khach', 'standby database', 'bastion host', 'public IP',
                   'EC2 phải có IP công khai', 'Redis cache', 'Multi-AZ', 'ASG', 'S3 bucket',
                   'CloudFront', 'AWS WAF', 'SSH', 'VPN', 'RDS MySQL', 'Aurora', 'Lambda',
                   '2 web và 3 worker EC2', 'HTTPS', 'disk 2 TB', 'm5.large', 'one server per zone']
        for base in ['VPC NAT 2 AZ 2 EC2', 'public ALB with two EC2 in two zones',
                     '2 EC2 riêng với PostgreSQL ở 2 zone']:
            for phrase in phrases:
                with self.subTest(base=base, phrase=phrase):
                    self.assertTrue(requested(base + ' and ' + phrase))
                    if phrase == 'Multi-AZ' and 'PostgreSQL' in base:
                        plan = network(base + ' and ' + phrase + ' in Tokyo', [], True)
                        db = load_hcl(build(plan)['files']['main.tf'])['resource']['aws_db_instance']['database']
                        self.assertTrue(db['multi_az'])
                        self.assertFalse(db['publicly_accessible'])
                        self.assertTrue(db['storage_encrypted'])
                    else:
                        with self.assertRaises(AgentError) as error:
                            network(base + ' and ' + phrase, [], True)
                        self.assertIn(phrase, str(error.exception))

    def test_requested_settings(self):
        b = network('VPC in Tokyo two NAT gateways 2 private EC2 t3.small disk 40 GB', [], False)
        r = load_hcl(build(b)['files']['main.tf'])['resource']
        for vm in r['aws_instance'].values():
            self.assertEqual('t3.small', vm['instance_type'])
            self.assertEqual(40, vm['root_block_device']['volume_size'])
            self.assertTrue(vm['root_block_device']['encrypted'])
        for i in (1, 2):
            self.assertEqual(f'${{aws_nat_gateway.nat_{i}.id}}', r['aws_route'][f'private_default_{i}']['nat_gateway_id'])
            self.assertEqual(f'${{aws_subnet.edge_{i}.id}}', r['aws_nat_gateway'][f'nat_{i}']['subnet_id'])

    def test_database_wordings(self):
        for name in ('database PostgreSQL', 'PostgreSQL database', 'PostgreSQL trên RDS', 'Amazon RDS for PostgreSQL',
                     'cơ sở dữ liệu PostgreSQL', 'db postgres', 'database'):
            with self.subTest(name=name):
                left = []
                result = network(f'Website bán giày cần load balancer với 2 EC2 và {name}, 2 zone, ở Singapore', [], True, left)
                self.assertEqual(1, sum(r['type'] == 'rds.instance' for r in result['resources']))
                self.assertEqual([], left)
        with self.assertRaisesRegex(Exception, 'database Oracle'):
            network('Website cần load balancer với 2 EC2 và database Oracle, 2 zone', [], True, [])

    def test_unsupported_wordings(self):
        cases = [
            ('VPC NAT 2 AZ, public subnet for EC2', 'public subnet for EC2'),
            ('VPC NAT 2 AZ, đặt 2 EC2 vào mạng công cộng', 'mạng công cộng'),
            ('VPC NAT 2 AZ, EC2 chạy apache', 'chạy apache'),
            ('VPC NAT 2 AZ, EC2 dùng ubuntu', 'dùng ubuntu'),
            ('VPC NAT 2 AZ, EC2 ra Internet trực tiếp', 'EC2 ra Internet trực tiếp'),
            ('VPC, NAT, gan IP public cho EC2', 'gan IP public cho EC2'),
            ('ALB, EC2 in a public subnet', 'EC2 in a public subnet'),
            ('VPC NAT 2 AZ, EC2 trong subnet public', 'EC2 trong subnet public'),
            ('VPC 3 zones, two NAT gateways', 'two NAT gateways'),
            ('VPC NAT, EC2 cài sẵn Apache', 'cài sẵn Apache'),
            ('EC2 ALB, PostgreSQL có máy dự phòng', 'có máy dự phòng'),
            ('VPC NAT 2 zones, 2 web và 3 worker EC2', '5 máy có 2 vai trò'),
            ('VPC NAT 2 AZ, 2 web va 3 worker EC2', '2 web va 3 worker EC2'),
            ('ALB EC2, add a standby replica', 'standby replica'),
            ('2 EC2, RDS MariaDB', 'RDS MariaDB'),
            ('ALB with EC2, TLS certificate', 'TLS certificate'),
            ('VPC NAT, máy EC2 8GB RAM', '8GB RAM'),
            ('VPC NAT, IPv6', 'IPv6'),
            ('EC2 ALB, thêm máy lúc đông người', 'thêm máy lúc đông người'),
            ('VPC NAT EC2, thêm máy chủ trung gian', 'máy chủ trung gian'),
            ('VPC NAT, EC2 mỗi zone một máy', 'mỗi zone một máy'),
        ]
        for request, phrase in cases:
            with self.subTest(request=request):
                with self.assertRaises(AgentError) as error:
                    network(request, [], True)
                self.assertIn(phrase, str(error.exception))

    def test_isolated_server_stays_in_catalog(self):
        for phrase in ('không inbound hoặc NAT', 'without inbound or NAT', 'khong can NAT', 'no NAT gateway'):
            with self.subTest(phrase=phrase):
                self.assertFalse(requested('VPC EC2 private, ' + phrase + ', S3 private'))

    def test_empty_subnets_stay_out_of_the_picture(self):
        files = build(network('public ALB in Singapore, two EC2 across 2 AZs with RDS PostgreSQL', [], False))['files']
        doc = load_hcl(files['main.tf'])
        count = len(doc['resource']['aws_subnet'])

        def shown(xml):
            self.assertEqual([], layout(xml))
            cells = [c for c in ET.fromstring(xml).iter('mxCell') if c.get('parent') != 'details']
            return {c.get('id') for c in cells if c.get('id').startswith('aws_subnet.')}, {c.get('parent') for c in cells}

        subnets, parents = shown(files['architecture.drawio'])
        self.assertLess(len(subnets), count)
        self.assertLessEqual(subnets, parents)
        # A design that is only a network still shows all of it.
        doc['resource'] = {k: v for k, v in doc['resource'].items()
                           if k in ('aws_vpc', 'aws_subnet', 'aws_internet_gateway', 'aws_route', 'aws_route_table', 'aws_route_table_association')}
        subnets, _ = shown(diagram(doc, 'candidate', blueprint=True)[1])
        self.assertEqual(count, len(subnets))
