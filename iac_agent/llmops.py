"""Fixed LLMOps catalog. The only input is a certified model-source choice."""
import base64
import io
import json
import zipfile

from .blueprint_contract import require
from .hcl import Template, load_hcl, render_hcl
from .terraform import PUBLIC_ACCESS_FLAGS, TERRAFORM_SETTINGS, PROVIDER_VERSION, json_text, sha256

REGION = 'us-east-1'
ACCOUNT = '${data.aws_caller_identity.current.account_id}'
BUCKET = '${aws_s3_bucket.data.id}'
S3 = 's3://' + BUCKET + '/'
OBJECTS = '${aws_s3_bucket.data.arn}/'
GROUP = '${aws_sagemaker_model_package_group.models.model_package_group_name}'
PIPELINE_ROLE = '${aws_iam_role.pipeline.arn}'
IMAGE = '${aws_ecr_repository.jobs.repository_url}:v1'
MODEL = 'amazon.nova-lite-v1:0'

DEPLOY = '''"""Start a Bedrock import only for a still-approved version of this group."""
import os
import boto3


def handler(event, context):
    arn = event['detail']['ModelPackageArn']
    package = boto3.client('sagemaker').describe_model_package(ModelPackageName=arn)
    if package['ModelApprovalStatus'] != 'Approved' or package['ModelPackageGroupName'] != os.environ['GROUP']:
        raise ValueError('Approval required')
    uri = package['CustomerMetadataProperties']['BedrockSource']
    if not uri.startswith('s3://' + os.environ['BUCKET'] + '/approved/'):
        raise ValueError('Invalid model location')
    name = os.environ['GROUP'] + '-' + str(package['ModelPackageVersion'])
    return boto3.client('bedrock').create_model_import_job(
        jobName=name, importedModelName=name, clientRequestToken=name,
        roleArn=os.environ['IMPORT_ROLE'], modelDataSource={'s3DataSource': {'s3Uri': uri}},
        jobTags=[{'key': 'Pipeline', 'value': os.environ['GROUP']}])['jobArn']
'''

EVALUATE = '''"""PLACEHOLDER. Replace the test loader, scoring and result format before enabling."""
import json
import os
import boto3


def handler(event, context):
    s3 = boto3.client('s3')
    bucket = os.environ['BUCKET']
    def read(key):
        return s3.get_object(Bucket=bucket, Key=key)['Body'].read().decode()
    prompt = read('prompts/prompt.txt')
    tests = json.loads(read('tests/cases.json'))
    runtime = boto3.client('bedrock-runtime')
    results = []
    for case in tests:
        response = runtime.converse(modelId=os.environ['MODEL'], messages=[
            {'role': 'user', 'content': [{'text': prompt}, {'text': case['input']}]}])
        results.append(response['output']['message']['content'])
    s3.put_object(Bucket=bucket, Key='results/' + context.aws_request_id + '.json',
                  Body=json.dumps(results).encode())
'''


def encoded(value):
    return Template(json.dumps(value, separators=(',', ':')))


def statement(actions, resource, **conditions):
    return dict(Effect='Allow', Action=actions.split(), Resource=resource, **conditions)


def policy(*statements):
    return encoded(dict(Version='2012-10-17', Statement=list(statements)))


def pipeline():
    # Isolate model files by execution. Bedrock requires a directory of uncompressed
    # Hugging Face weights, not the model.tar.gz that SageMaker puts in the registry.
    def path(prefix):
        return {'Std:Join': dict(On='/', Values=[S3 + prefix, {'Get': 'Execution.PipelineExecutionId'}])}

    def source(uri):
        return dict(S3Uri=uri, S3DataType='S3Prefix', S3DataDistributionType='FullyReplicated')

    def processing(name, data, output):
        def mount(key, uri):
            return dict(InputName=key, S3Input=dict(**source(uri), LocalPath='/opt/ml/processing/' + key,
                                                   S3InputMode='File'))
        return dict(Name=name, Type='Processing', Arguments=dict(
            RoleArn=PIPELINE_ROLE, AppSpecification=dict(ImageUri=IMAGE,
                ContainerEntrypoint=['python3', '/opt/ml/processing/code/' + name.lower() + '.py']),
            ProcessingResources=dict(ClusterConfig=dict(InstanceCount=1, InstanceType='ml.m5.xlarge', VolumeSizeInGB=100)),
            ProcessingInputs=[mount('code', S3 + 'scripts/' + name.lower() + '.py'), mount('input', data)],
            ProcessingOutputConfig=dict(Outputs=[dict(OutputName='output', S3Output=dict(
                S3Uri=output, LocalPath='/opt/ml/processing/output', S3UploadMode='EndOfJob'))])))

    artifact = {'Get': 'Steps.Training.ModelArtifacts.S3ModelArtifacts'}
    train = dict(Name='Training', Type='Training', DependsOn=['Processing'], Arguments=dict(
        RoleArn=PIPELINE_ROLE, AlgorithmSpecification=dict(TrainingImage=IMAGE, TrainingInputMode='File',
            ContainerEntrypoint=['python3', '/opt/ml/input/data/code/train.py']),
        InputDataConfig=[dict(ChannelName=k, DataSource=dict(S3DataSource=source(uri)))
                         for k,uri in [('train', path('processed')), ('code', S3 + 'scripts/train.py')]],
        OutputDataConfig=dict(S3OutputPath=S3 + 'artifacts/'),
        ResourceConfig=dict(InstanceCount=1, InstanceType='ml.g5.xlarge', VolumeSizeInGB=100),
        StoppingCondition=dict(MaxRuntimeInSeconds=3600)))
    register = dict(Name='Register', Type='RegisterModel', DependsOn=['Evaluation'], Arguments=dict(
        ModelPackageGroupName=GROUP, ModelApprovalStatus='PendingManualApproval',
        CustomerMetadataProperties=dict(BedrockSource=path('approved')),
        InferenceSpecification=dict(Containers=[dict(Image=IMAGE, ModelDataUrl=artifact)],
                                    SupportedContentTypes=['application/json'], SupportedResponseMIMETypes=['application/json'])))
    return encoded(dict(Version='2020-12-01', Parameters=[], Steps=[
        processing('Processing', S3 + 'data/', path('processed')), train,
        processing('Evaluation', artifact, path('approved')), register]))


def compile_design(fine):
    resources = {}
    data = dict(aws_caller_identity=dict(current={}))
    files = {}
    prefix = 'tune' if fine else 'eval'

    def add(kind, label, **body):
        resources.setdefault('aws_' + kind, {})[label] = body

    def role(key, service, *permissions):
        trust = dict(Effect='Allow', Action='sts:AssumeRole', Principal=dict(Service=service + '.amazonaws.com'))
        if service in ('scheduler', 'bedrock'):
            trust['Condition'] = dict(StringEquals={'aws:SourceAccount': ACCOUNT})
        add('iam_role', key, name=prefix + '-' + key, assume_role_policy=policy(trust))
        add('iam_role_policy', key, role='${aws_iam_role.' + key + '.name}', policy=policy(*permissions))

    add('s3_bucket', 'data', bucket_prefix=prefix + '-', force_destroy=False)
    add('s3_bucket_public_access_block', 'data', bucket=BUCKET, **dict.fromkeys(PUBLIC_ACCESS_FLAGS, True))
    add('s3_bucket_server_side_encryption_configuration', 'data', bucket=BUCKET,
        rule=dict(apply_server_side_encryption_by_default=dict(sse_algorithm='AES256')))
    add('cloudwatch_log_group', 'function', name='/aws/lambda/' + prefix, retention_in_days=14)
    logs = statement('logs:CreateLogStream logs:PutLogEvents', '${aws_cloudwatch_log_group.function.arn}:log-stream:*')
    env = dict(BUCKET=BUCKET)
    if fine:
        add('ecr_repository', 'jobs', name=prefix, image_tag_mutability='IMMUTABLE')
        add('sagemaker_model_package_group', 'models', model_package_group_name=prefix + '-models')
        group = '${aws_sagemaker_model_package_group.models.arn}'
        sm = 'arn:aws:sagemaker:' + REGION + ':' + ACCOUNT + ':'
        packages = sm + 'model-package/' + GROUP + '/*'
        role('pipeline', 'sagemaker',
             statement('iam:PassRole', PIPELINE_ROLE, Condition=dict(StringEquals={'iam:PassedToService': 'sagemaker.amazonaws.com'})),
             statement('sagemaker:CreateTrainingJob sagemaker:DescribeTrainingJob sagemaker:StopTrainingJob', sm + 'training-job/pipelines-*'),
             statement('sagemaker:CreateProcessingJob sagemaker:DescribeProcessingJob sagemaker:StopProcessingJob', sm + 'processing-job/pipelines-*'),
             statement('sagemaker:CreateModelPackage sagemaker:DescribeModelPackage', [group, packages]),
             statement('sagemaker:DescribeModelPackageGroup', group),
             statement('s3:ListBucket s3:GetBucketLocation', '${aws_s3_bucket.data.arn}'),
             statement('s3:GetObject', [OBJECTS + k + '/*' for k in ('data','scripts','processed','artifacts')]),
             statement('s3:PutObject', [OBJECTS + k + '/*' for k in ('processed','artifacts','approved')]),
             statement('ecr:GetAuthorizationToken', '*'),
             statement('ecr:BatchGetImage ecr:GetDownloadUrlForLayer ecr:BatchCheckLayerAvailability', '${aws_ecr_repository.jobs.arn}'),
             statement('logs:CreateLogGroup logs:CreateLogStream logs:PutLogEvents', [
                 'arn:aws:logs:' + REGION + ':' + ACCOUNT + ':log-group:/aws/sagemaker/' + k + 'Jobs:*'
                 for k in ('Training','Processing')]))
        role('import', 'bedrock',
             statement('s3:ListBucket s3:GetBucketLocation', '${aws_s3_bucket.data.arn}'),
             statement('s3:GetObject', OBJECTS + 'approved/*'))
        role('function', 'lambda', logs, statement('sagemaker:DescribeModelPackage', packages),
             statement('iam:PassRole', '${aws_iam_role.import.arn}',
                       Condition=dict(StringEquals={'iam:PassedToService': 'bedrock.amazonaws.com'})),
             statement('bedrock:CreateModelImportJob', '*', Condition=dict(StringEquals={'aws:RequestTag/Pipeline': GROUP})))
        env.update(GROUP=GROUP, IMPORT_ROLE='${aws_iam_role.import.arn}')
        for script, goal in [('processing', 'Prepare data in /opt/ml/processing/output'),
                             ('train', 'Train and save weights to /opt/ml/model'),
                             ('evaluation', 'Score model.tar.gz and export compatible safetensors, config and tokenizer to /opt/ml/processing/output')]:
            filename = script + '.py'
            files[filename] = '# PLACEHOLDER / MÃ MẪU — ' + goal + '\nraise NotImplementedError("Replace before use")\n'
            add('s3_object', script, bucket=BUCKET, key='scripts/' + filename, source=filename)
        add('sagemaker_pipeline', 'training', pipeline_name=prefix, pipeline_display_name=prefix,
            role_arn=PIPELINE_ROLE, pipeline_definition=pipeline())
        role('timer', 'scheduler', statement('sagemaker:StartPipelineExecution', '${aws_sagemaker_pipeline.training.arn}'))
        target = dict(arn='arn:aws:scheduler:::aws-sdk:sagemaker:startPipelineExecution',
                      input=encoded(dict(PipelineName='${aws_sagemaker_pipeline.training.pipeline_name}')))
        add('cloudwatch_event_rule', 'approved', name=prefix + '-approved', event_pattern=encoded({
            'source': ['aws.sagemaker'], 'detail-type': ['SageMaker Model Package State Change'],
            'detail': dict(ModelPackageGroupName=[GROUP], ModelApprovalStatus=['Approved'], ModelPackageStatus=['Completed'])}))
        add('cloudwatch_event_target', 'deploy', rule='${aws_cloudwatch_event_rule.approved.name}',
            arn='${aws_lambda_function.task.arn}')
        add('lambda_permission', 'approved', action='lambda:InvokeFunction', principal='events.amazonaws.com',
            function_name='${aws_lambda_function.task.function_name}', source_arn='${aws_cloudwatch_event_rule.approved.arn}')
    else:
        data['aws_bedrock_foundation_model'] = dict(ready=dict(model_id=MODEL))
        model = '${data.aws_bedrock_foundation_model.ready.model_arn}'
        env.update(MODEL=model)
        role('function', 'lambda', logs, statement('bedrock:InvokeModel', model),
             statement('s3:GetObject', [OBJECTS + 'prompts/prompt.txt', OBJECTS + 'tests/cases.json']),
             statement('s3:PutObject', OBJECTS + 'results/*'))
        target = dict(arn='${aws_lambda_function.task.arn}')
        role('timer', 'scheduler', statement('lambda:InvokeFunction', target['arn']))
    add('scheduler_schedule', 'daily', name=prefix, schedule_expression='rate(1 day)', state='DISABLED',
        flexible_time_window=dict(mode='OFF'), target=dict(**target, role_arn='${aws_iam_role.timer.arn}'))
    files['handler.py'] = DEPLOY if fine else EVALUATE
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr(zipfile.ZipInfo('handler.py'), files['handler.py'])
    add('s3_object', 'code', bucket=BUCKET, key='lambda/' + sha256(files['handler.py']) + '.zip',
        content_base64=base64.b64encode(archive.getvalue()).decode())
    add('lambda_function', 'task', function_name=prefix, role='${aws_iam_role.function.arn}',
        s3_bucket=BUCKET, s3_key='${aws_s3_object.code.key}', runtime='python3.12',
        handler='handler.handler', timeout=120, environment=dict(variables=env))
    add('cloudwatch_metric_alarm', 'errors', alarm_name=prefix + '-errors', namespace='AWS/Lambda',
        metric_name='Errors', statistic='Sum', comparison_operator='GreaterThanThreshold',
        threshold=0, period=300, evaluation_periods=1, treat_missing_data='notBreaching',
        dimensions=dict(FunctionName='${aws_lambda_function.task.function_name}'))
    return dict(terraform=TERRAFORM_SETTINGS, provider=dict(aws=dict(region=REGION)), data=data, resource=resources), files


def review(source, fine):
    """Read back the entire closed catalog, including inline policies and Step arguments."""
    parsed = load_hcl(source)
    expected, _ = compile_design(fine)
    require(parsed == expected, 'llmops.coverage')
    resources = parsed['resource']
    require(resources['aws_scheduler_schedule']['daily']['state'] == 'DISABLED', 'llmops.schedule')
    for role in resources['aws_iam_role_policy'].values():
        for grant in json.loads(role['policy'])['Statement']:
            if grant['Resource'] == '*':
                require(grant['Action'] in (['ecr:GetAuthorizationToken'], ['bedrock:CreateModelImportJob']),
                        'llmops.iam')
    if fine:
        steps = json.loads(resources['aws_sagemaker_pipeline']['training']['pipeline_definition'])['Steps']
        require(steps[-1]['Arguments']['ModelApprovalStatus'] == 'PendingManualApproval', 'llmops.approval')
    return parsed


def run(workflow, choice, language, update, prepare_only):
    from .costs.planning import DEFAULT_USAGE, plan_cost
    from . import activity
    from .diagram import diagram
    from .terraform_cli import terraform_checks

    fine = choice == 'fine_tune'
    services = ['Amazon S3', 'Amazon Bedrock', 'AWS Lambda', 'EventBridge Scheduler', 'Amazon CloudWatch']
    if fine:
        services.insert(1, 'Amazon SageMaker AI')
        services.append('Amazon ECR')
    spec = dict(llmops=choice, region=REGION, resources=services)
    requirements = dict(profile='llmops', spec=spec, assumptions=[])
    if prepare_only:
        return dict(status='READY', requirements=requirements, cloudformation=False)
    update('REQUIREMENTS', {'requirements': requirements})
    update('GENERATING')
    document, files = compile_design(fine)
    source = render_hcl(document)
    activity.candidate(document, source)
    digest = sha256(source)
    parsed = review(source, fine)
    graph, xml = diagram(parsed, digest, blueprint=True)
    checks = [dict(id=key, required=True, status='PASS', evidence=dict(file='main.tf'))
              for key in ('terraform.hcl', 'aws.region', 'llmops.coverage', 'llmops.schedule', 'llmops.iam', 'diagram.facts')]
    if fine:
        checks.append(dict(id='llmops.approval', required=True, status='PASS', evidence=dict(file='main.tf')))
    checks.extend(terraform_checks(source, workflow.terraform, workflow.validation == 'terraform', update))
    require(all(c['status'] == 'PASS' or not c['required'] for c in checks), 'llmops.validation')
    report = dict(profile=workflow.validation, provider='catalog', provider_version=PROVIDER_VERSION,
                  candidate_sha256=digest, attempts=1, checks=checks)
    if workflow.validation == 'terraform':
        files['.terraform.lock.hcl'] = workflow.terraform.lock
    message = ('Mình đã viết Terraform cho LLMOps. Chưa tạo tài nguyên trên AWS. Lịch đang tắt. ' if language == 'vi' else
               'LLMOps Terraform is ready. No AWS resources were created. The schedule is disabled. ')
    if fine:
        message += ('Bạn cần thay mã mẫu xử lý, huấn luyện và đánh giá, rồi cung cấp image. Chỉ model được duyệt mới được nhập vào Amazon Bedrock.' if language == 'vi' else
                    'Replace the placeholder processing, training and evaluation scripts and supply an image. Only approved models are imported into Amazon Bedrock.')
        notes = ('Push your Python training/processing image to the generated ECR repository (tag v1). '
                 'Replace processing.py, train.py and evaluation.py before uploading scripts. Put input under data/. '
                 'Evaluation must export a Bedrock-compatible Hugging Face directory. Check the files before manual approval. '
                 'Approval triggers a paid asynchronous import. Invoke the resulting imported model ARN after it completes.\n'
                 'Thay ba tệp Python mẫu, đưa image Python lên ECR với thẻ v1 và dữ liệu vào data/. '
                 'Kiểm tra thư mục Hugging Face tương thích Bedrock trước khi duyệt. Việc duyệt kích hoạt nhập model có tính phí.')
    else:
        notes = ('Set prompts/prompt.txt and tests/cases.json (array of objects with input). Results go to results/. '
                 'Replace handler.py and update the ZIP in aws_s3_object.code before enabling the schedule.\n'
                 'Cung cấp prompt, bộ kiểm thử và thay handler.py cùng bản ZIP trước khi bật lịch.')
        message += ('Bạn cần thay mã đánh giá mẫu trước khi chạy Amazon Nova Lite.' if language == 'vi' else
                    'Replace the placeholder evaluation code before running Amazon Nova Lite.')
    files.update({'main.tf': source, 'architecture.drawio': xml, 'graph.json': json_text(graph),
                  'design.json': json_text(spec), 'check-report.json': json_text(report),
                  'monthly-cost.json': json_text(plan_cost(parsed, DEFAULT_USAGE, digest)),
                  'requirements.json': json_text(requirements), 'README.md': message + '\n\n' + notes + '\n'})
    files['manifest.json'] = json_text(dict(candidate_sha256=digest, profile=workflow.validation,
        architecture_standard=graph['standard'], artifacts={
            k: dict(sha256=sha256(v), bytes=len(v.encode())) for k,v in files.items()}))
    return dict(status='SUCCEEDED', report=report, files=files, assumptions=[],
                requirements=requirements, assistant_message=message)
