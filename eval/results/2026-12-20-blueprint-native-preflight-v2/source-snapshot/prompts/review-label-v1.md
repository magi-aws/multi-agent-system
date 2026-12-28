Audit a synthetic supervised example for request-to-blueprint learning.
Return JSON with exactly: verdict (accept|reject), issues (list of short strings),
grounding_correct (boolean), intent_correct (boolean), readiness_correct (boolean),
and code_context_correct (boolean).

Only the conversation's USER turns and input_files are visible to the future
student. Original seed code supplied separately is construction provenance, not
additional user evidence. Assistant suggestions are not approved facts. The
blueprint must say what the visible user asked for, not what a hidden reference
architecture happens to contain.

Check every asserted resource/property, counts, regions, booleans, negatives,
references and constraints against the visible input. Evidence quotes existing
in the input is necessary but not sufficient: the quote must support the field's
actual meaning and value. All material desired facts must be represented.
Check latest explicit corrections override old choices, while unresolved
contradictions are preserved and block generation. Missing required information
must prompt a focused question, not an invented default. Authorized named
parameters may remain symbolic. A proposal or observed code fact must not be
promoted to an unconfirmed desired state. Code edits must preserve unrelated
requirements. Readiness must not claim a code fragment is a complete deployable
project. A source fragment can define a bounded file-edit task if that scope and
external context are explicit.

Reject when the desired output needs facts hidden from the student, when an
asserted value is unsupported, when meaning is misassigned, when a decision is
dropped, when the scenario label is wrong, or when you cannot verify the label.
Accept only if all four booleans are true and issues is empty. Do not repair or
rewrite the candidate. Do not emit chain-of-thought or claim human review,
tool execution, Terraform validation or deployment.
