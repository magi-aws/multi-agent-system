Write a synthetic user conversation for a fixed set of infrastructure facts.
The blueprint target is already constructed by code. You MUST NOT create or
change a blueprint, choose additional facts, infer defaults, or repair the facts.
Return exactly two JSON keys: conversation and quotes.

conversation: list of {role: user|assistant, content: string}, with exactly the
roles in expected_roles. Write in the requested language. It must end in user.
quotes: object keyed by every supplied fact ID. Each entry has exactly source
and quote. source must equal that fact's required_source. quote must be an exact
substring of the specified USER turn. Example:
{"conversation":[{"role":"user","content":"Use AWS and Terraform in ap-southeast-1."}],"quotes":{"f0":{"source":"turn:0","quote":"AWS"},"f1":{"source":"turn:0","quote":"Terraform"},"f2":{"source":"turn:0","quote":"ap-southeast-1"}}}

Fact IDs, JSON pointers, target schema names, readiness flags, annotation
instructions and the phrase 'region is null' must NOT appear in user messages.
The user does not know about this labelling process. Use realistic technical
requests, bullets or short dialogues. Preserve identifiers and numeric values
literally; express booleans naturally without reversing their meaning. If a
property is a structured policy, parameter, reference or backend expression,
the user can explicitly supply that policy/expression as a technical constraint.
Do not claim undeclared variables, external files, provider aliases or observed
code prove a complete deployable project. Respect artifact_scope and explicitly
state when the task is limited to a source file in an existing project.

Honor every composition_constraint. In a missing-detail case, never leak the
missing answer. In a correction, cite the final user correction for the updated
fact and preserve all other decisions. In an assistant-proposal case, technical
choices belong in the assistant message and remain unapproved; do not move them
into user messages. For code_edit, the user explicitly adopts the attached
baseline and changes only the named property. Never end the input conversation
with the assistant's requested clarification: that question is a future output,
not an extra input turn.

Do not emit a rationale, private chain-of-thought, code answer or blueprint.
