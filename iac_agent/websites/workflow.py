"""Website assistance composes intake, typed rendering, checks, diagrams and costing."""

from .. import activity
from ..budget import limited

from ..costs.planning import DEFAULT_USAGE, plan_cost
from ..diagram import diagram
from ..cloudformation import artifacts
from ..terraform import json_text, sha256
from ..terraform_cli import terraform_checks
from ..providers import AgentError
from ..choices import apply_defaults, record_defaults
from ..clarification import clarify
from .intake import PROMPT, VERSION, access_question, fixture, ground_unknown_application, missing_questions, parse, resolve
from . import static, terraform
from ..catalog import REGIONS
from .intake import static_requested


def run_website(request, answers, update, *, language, prepare_only=False, generate=None, frozen=None, validator=None,
                validation='catalog', provider='fixture', cost_estimator=None):
    vi = language == 'vi'
    site = frozen.get('profile') == 'static' if frozen else static_requested(request, answers)
    template = static if site else terraform
    version = static.VERSION if site else VERSION
    if site and frozen is None:
        update('REQUIREMENTS')
        frozen = static.prepare(request, answers)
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
            if prepare_only and pending['id'] != 'website_scope':
                questions = missing_questions(facts, vi)
                if len(questions) > 1:
                    return {'status': 'WAITING_FOR_INPUT', 'questions': questions, 'assumptions': []}
            pending = clarify(pending, language=language, generate=generate, request=request, answers=answers,
                              evidence={'facts': facts, 'additional_requirements': extra})
            return {'status': 'WAITING_FOR_INPUT', 'questions': [pending], 'assumptions': []}
        requirements = {'catalog_version': VERSION, 'profile': 'web_server', 'facts': facts, 'spec': spec,
                        'assumptions': [{'field': 'network', 'value': 'public HTTP, SSM administration',
                                         'reason': 'Website server profile selected by the user; no inbound SSH.'}],
                        'dod': [{'id': x, 'required': True} for x in ('web.region', 'web.network', 'web.http_only', 'web.instance', 'web.ssm_access')]}
        record_defaults(requirements, answers)
    else:
        if frozen.get('catalog_version') != version:
            raise AgentError('CATALOG_VERSION_CHANGED', 'Website profile changed; start a new request.')
        requirements, spec = frozen, frozen['spec']
    if prepare_only:
        return dict(status='READY', requirements=requirements, cloudformation=True)
    update('DESIGN', {'requirements': requirements})
    update('GENERATING')
    source = template.render(spec)
    update('VALIDATING')
    document, checks = template.verify(source, spec)
    activity.candidate(document, source)
    activity.note('Reviewer', 'check', 'design', 'failed' if any(c['required'] and c['status'] != 'PASS' for c in checks) else 'done',
                  resources=sum(map(len, document['resource'].values())) if document else 0)
    checks.extend(terraform_checks(source, validator, validation == 'terraform', update))
    checks.extend({'id': tool, 'required': False, 'status': 'SKIPPED',
                   'evidence': {'reason': 'Scanner is not integrated in this profile yet.'}}
                  for tool in ('tflint', 'checkov'))
    report = {'profile': validation, 'provider': provider, 'catalog_version': version, 'attempts': 1,
              'candidate_sha256': sha256(source), 'checks': checks}
    failed = [c for c in checks if c['required'] and c['status'] != 'PASS']
    if document is None or failed:
        return {'status': 'FAILED', 'report': report, 'error': {'code': 'TERRAFORM_CHECK_FAILED',
                'message': 'Website Terraform did not pass required checks; no artifacts were published.'}}
    update('FINALIZING')
    graph, xml = diagram(document, sha256(source))
    cost = plan_cost(document, DEFAULT_USAGE, sha256(source))
    if cost_estimator:
        with activity.step("Draw", "tool", "AWS pricing"):
            cost = limited('tool')(cost_estimator)(cost)
    files = {'main.tf': source, 'requirements.json': json_text(requirements),
             'design.json': json_text(dict(topology='static', **spec) if site else {'topology': 'public_web_server', 'region': spec['region'],
                                       'application': spec['application'], 'delivery': spec['delivery']}),
             'check-report.json': json_text(report), 'architecture.drawio': xml,
             'graph.json': json_text(graph), 'monthly-cost.json': json_text(cost), 'README.md': template.guide(spec)}
    if validation == 'terraform':
        files['.terraform.lock.hcl'] = validator.lock
    files.update(artifacts(document, static.stack(spec) if site else None))
    files['manifest.json'] = json_text({'candidate_sha256': sha256(source), 'profile': validation,
        'architecture_standard': graph['standard'], 'artifacts': {
            name: {'sha256': sha256(text), 'bytes': len(text.encode())} for name, text in files.items()}})
    region = spec['region']
    place = f"{REGIONS[region]} ({region})"
    message = (f"Xong rồi! Mình đã viết code cho một server web Amazon EC2 ở {place}. Bạn xem sơ đồ bên cạnh nhé. Chưa có gì được tạo trên AWS đâu."
               if vi else f"The code is ready for an Amazon EC2 web server in {place}. No AWS resources were created.")
    if site:
        message = ('Xong rồi! Trang của bạn sẽ cất file ở Amazon S3, còn Amazon CloudFront lo đưa trang tới người xem. '
                   'Bạn xem sơ đồ bên cạnh nhé. Chưa có gì được tạo trên AWS đâu. Domain riêng thì gắn thêm sau cũng được.' if vi else
                   'The code for your site is ready: Amazon S3 keeps the files and Amazon CloudFront delivers the pages. '
                   'Nothing was created on AWS. You can add your own domain later.')
    return {'status': 'SUCCEEDED', 'report': report, 'files': files, 'assistant_message': message}
