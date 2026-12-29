"""Website assistance composes intake, typed rendering, checks, diagrams and costing."""

from ..budget import limited

from ..costs.planning import DEFAULT_USAGE, plan_cost
from ..diagram import diagram
from ..cloudformation import artifacts
from ..terraform import json_text, sha256
from ..terraform_cli import terraform_checks
from ..providers import AgentError
from ..choices import apply_defaults, record_defaults
from ..clarification import clarify
from .intake import PROMPT, VERSION, access_question, fixture, ground_unknown_application, parse, resolve
from .terraform import guide, render, verify


def run_website(request, answers, update, *, language, generate=None, frozen=None, validator=None,
                validation='catalog', provider='fixture', cost_estimator=None):
    vi = language == 'vi'
    if frozen is None:
        update('REQUIREMENTS')
        if pending := access_question(request, answers, vi):
            return {'status': 'WAITING_FOR_INPUT', 'questions': [pending], 'assumptions': []}
        extraction = generate(PROMPT, {'request': request, 'answers': answers}, parse) if generate else parse(fixture(request, answers))
        facts, extra = extraction
        facts = ground_unknown_application(facts, request, answers)
        apply_defaults(facts, answers)
        spec, pending = resolve(facts, extra, vi)
        if pending:
            pending = clarify(pending, language=language, generate=generate, request=request, answers=answers,
                              evidence={'facts': facts, 'additional_requirements': extra})
            return {'status': 'WAITING_FOR_INPUT', 'questions': [pending], 'assumptions': []}
        requirements = {'catalog_version': VERSION, 'profile': 'web_server', 'facts': facts, 'spec': spec,
                        'assumptions': [{'field': 'network', 'value': 'public HTTP, SSM administration',
                                         'reason': 'Website server profile selected by the user; no inbound SSH.'}],
                        'dod': [{'id': x, 'required': True} for x in ('web.region', 'web.network', 'web.http_only', 'web.instance', 'web.ssm_access')]}
        record_defaults(requirements, answers)
    else:
        if frozen.get('catalog_version') != VERSION:
            raise AgentError('CATALOG_VERSION_CHANGED', 'Website profile changed; start a new request.')
        requirements, spec = frozen, frozen['spec']
    update('DESIGN', {'requirements': requirements})
    update('GENERATING')
    source = render(spec)
    update('VALIDATING')
    document, checks = verify(source, spec)
    checks.extend(terraform_checks(source, validator, validation == 'terraform', update))
    checks.extend({'id': tool, 'required': False, 'status': 'SKIPPED',
                   'evidence': {'reason': 'Scanner is not integrated in this profile yet.'}}
                  for tool in ('tflint', 'checkov'))
    report = {'profile': validation, 'provider': provider, 'catalog_version': VERSION, 'attempts': 1,
              'candidate_sha256': sha256(source), 'checks': checks}
    failed = [c for c in checks if c['required'] and c['status'] != 'PASS']
    if document is None or failed:
        return {'status': 'FAILED', 'report': report, 'error': {'code': 'TERRAFORM_CHECK_FAILED',
                'message': 'Website Terraform did not pass required checks; no artifacts were published.'}}
    update('FINALIZING')
    graph, xml = diagram(document, sha256(source))
    cost = plan_cost(document, DEFAULT_USAGE, sha256(source))
    if cost_estimator:
        cost = limited('tool')(cost_estimator)(cost)
    files = {'main.tf': source, 'requirements.json': json_text(requirements),
             'design.json': json_text({'topology': 'public_web_server', 'region': spec['region'],
                                       'application': spec['application'], 'delivery': spec['delivery']}),
             'check-report.json': json_text(report), 'architecture.drawio': xml,
             'graph.json': json_text(graph), 'monthly-cost.json': json_text(cost), 'README.md': guide(spec)}
    if validation == 'terraform':
        files['.terraform.lock.hcl'] = validator.lock
    files.update(artifacts(document))
    files['manifest.json'] = json_text({'candidate_sha256': sha256(source), 'profile': validation,
        'architecture_standard': graph['standard'], 'artifacts': {
            name: {'sha256': sha256(text), 'bytes': len(text.encode())} for name, text in files.items()}})
    message = (f"Mình đã viết xong mã Terraform cho máy chủ web {spec['instance_type']} tại {spec['region']}. Ai có địa chỉ đều mở được trang web (HTTP, cổng 80). Bạn quản trị máy qua Session Manager, không cần mở SSH.\n\n"
               if vi else f"I generated Terraform for a {spec['instance_type']} web server in {spec['region']}, with a public subnet, Internet Gateway, HTTP 80 and Session Manager administration. ")
    if spec['delivery'] == 'prepare':
        message += ('Máy mới chỉ có một trang kiểm tra, chưa có code website của bạn. '
                    if vi else 'This prepares the server for your application; Nginx is only a check page and your website code is not installed. ')
    else:
        message += ('Khi khởi động, máy sẽ chạy gói Docker bạn cung cấp. Mình chưa chạy thử gói này. '
                    if vi else 'Bootstrap is configured for your supplied Docker image; image availability and application health have not been tested. ')
    message += ('Chưa có gì được tạo trên AWS.\n\nViệc cần làm tiếp: tên miền, HTTPS và các phần bạn đã để lại sau. Bạn xem thêm ở mục Kiểm tra, Chi phí tháng và tệp README.md trong gói tải về.'
                if vi else 'No AWS resources were created. Review README.md, the checklist and Monthly cost; TLS/domain and deferred requirements remain follow-up work.')
    return {'status': 'SUCCEEDED', 'report': report, 'files': files, 'assistant_message': message}
