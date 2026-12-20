from copy import deepcopy
from projects import bp, index, project, seeds
from labels import scenarios


def annotate(i, v, translation, note):
    s = seeds[index[i]["id"]]
    name, base, edit = project(i, v)
    fmt = s["source_format"]
    cfn = i >= 64
    graph = bp.read_source(base, fmt)
    res = graph["resources"]
    parsed = graph["parsed"]
    rid = res[0]["id"]
    context = {}
    region = None
    if i == 6:
        region = "ap-south-1"
        context.update(
            backend=parsed["terraform"][-1]["backend"][0], environment_default="dev"
        )
    if i == 18:
        context.update(region_parameter="region")
    if i == 50:
        region = "us-west-2"
        context.update(
            image_lookup=dict(
                owner="Canonical",
                distribution="Ubuntu Server",
                release="20.04 LTS Focal Fossa",
                bits=64,
                most_recent=True,
            )
        )
    if cfn:
        context.update(
            template_context={k: x for k, x in parsed.items() if k != "Resources"},
            resource_metadata=parsed["Resources"][rid]["Metadata"],
        )
    variants = (
        scenarios
        if not cfn
        else {
            "inspect": (
                False,
                [
                    "Inspect the attached AWS CloudFormation template. Identify the IAM role, trust and permissions only. Do not change anything."
                ],
            ),
            "edit": (
                True,
                [
                    'Giữ nguyên mẫu AWS CloudFormation đính kèm, chỉ thêm Description cho vai trò IAM với giá trị chính xác "Managed by Platform".'
                ],
            ),
        }
    )
    for scenario, (vi, extra) in variants.items():
        inspect = scenario == "inspect"
        attach = inspect or scenario == "edit"
        files = {name: base} if attach else {}
        turns = (
            []
            if attach
            else [
                (
                    (
                        "Viết Terraform cho AWS, chỉ trả về HCL, không giải thích hay dùng Markdown. "
                        + translation
                    )
                    if vi
                    else index[i]["input_text"]
                )
            ]
        )
        turns += extra
        convo = [
            dict(
                role=(
                    "assistant"
                    if (scenario, n) in [("proposal", 2), ("followup", 2)]
                    else "user"
                ),
                content=t,
                source_id=f"turn:{n}",
            )
            for n, t in enumerate(turns)
        ]
        student = dict(
            conversation=convo,
            files=files,
            file_sources=["file:" + name] if attach else [],
        )
        b = bp.empty_blueprint()
        obs = deepcopy(res) if attach else []
        for r in obs:
            r["operation"] = "reference"
        b.update(
            intent="inspect" if inspect else "modify" if attach else "create",
            output_format=fmt,
            region=region,
            resources=[] if inspect else deepcopy(res),
            observed_resources=obs,
            constraints=deepcopy(context),
        )

        def ev(path, n=0):
            return dict(
                path=path,
                source="file:" + name if n < 0 else f"turn:{n}",
                quote=(
                    base
                    if n < 0
                    else (
                        turns[n].split("\n\n")[0]
                        if path == "/output_format"
                        else turns[n].split("\n\n")[-1]
                    )
                ),
            )

        evidence = b["evidence"]
        evidence.extend([ev("/intent"), ev("/output_format")])
        if attach:
            evidence.append(ev("/observed_resources/0", -1))
            if not inspect:
                b["constraints"]["preserve_baseline"] = "file:" + name
                evidence.append(ev("/constraints/preserve_baseline"))
                b["resources"][0]["operation"] = "update"
        if not inspect:
            if not attach:
                b["resources"][0]["id"] = "primary"
                if i == 50:
                    b["resources"][0]["properties"]["image_id"] = {
                        "lookup": "image_lookup"
                    }
            evidence.append(ev("/resources/0", -1 if attach else 0))
        for key in context:
            evidence.append(ev("/constraints/" + key, -1 if attach else 0))
        if region:
            evidence.append(ev("/region", -1 if attach else 0))
        if cfn and not inspect:
            b["resources"][0]["properties"]["description"] = "Managed by Platform"
            evidence.append(ev("/resources/0/properties/description"))
        blocked = scenario in ("proposal", "missing", "conflict")
        modified = scenario in ("edit", "correction", "followup")
        if not cfn and (modified or blocked):
            path = "/constraints/output/name"
            b["constraints"]["output"] = dict(
                resource=b["resources"][0]["id"],
                attribute="id",
                name=None if blocked else "infra_id",
            )
            evidence.append(ev("/constraints/output", 0 if attach else 1))
            if modified:
                evidence.append(ev(path, len(turns) - 1))
            if blocked:
                question = (
                    "What exact Terraform output name should I use?"
                    if not vi
                    else "Bạn chốt tên nào cho output ID?"
                )
                b["questions"].append(dict(path=path, question=question, blocking=True))
            if scenario == "proposal":
                b["proposals"].append(
                    dict(
                        path=path,
                        value="infra_id",
                        reason="Đề xuất ở turn:2 chưa được duyệt.",
                    )
                )
            if scenario == "conflict":
                b["conflicts"].append(
                    dict(
                        path=path,
                        values=["infra_id", "object_id"],
                        evidence=[ev(path, 1), ev(path, 2)],
                    )
                )
        b["ready"] = not inspect and not blocked
        bp.validate_blueprint(b, convo, files)
        code = edit if modified else base
        if b["ready"]:
            target = bp.read_source(code, fmt)
            expected = deepcopy(b["resources"])
            expected[0]["operation"] = "create"
            expected[0]["id"] = rid
            if i == 50:
                expected[0]["properties"]["image_id"] = res[0]["properties"]["image_id"]
                assert parsed["data"] == target["parsed"]["data"]
            assert target["resources"] == expected
            if modified and not cfn:
                assert target["parsed"]["output"] == [
                    {"infra_id": {"value": "${" + rid + ".id}"}}
                ]
            if modified and cfn:
                actual = target["parsed"]
                assert (
                    actual["Resources"][rid]["Properties"].pop("Description")
                    == "Managed by Platform"
                )
                assert actual == parsed
        yield scenario, "vi" if vi else "en", student, b, (
            {name: code} if b["ready"] else {}
        ), ("edit" if modified else "base")
