# Request-Chain Boundary Diagnosis (`request`)

Use for a page action, API call, gateway request, webhook, or multi-service flow that returned an error, timed out, or produced an unexpected state. Diagnosis is strictly read-only: do not edit code, change configuration, deploy, replay a mutating request, or write external data without separate authorization.

## 1. Establish the Request

Record the user action, environment class, approximate time window, entry route or operation, expected result, observed result, and any request or trace identifier. Redact credentials, personal data, private hosts, and unnecessary payload values.

Keep four observation planes distinct:
- User-visible page or client state;
- Transport status (HTTP status, timeout, connection reset);
- Application or business-envelope status carried inside a HTTP 200 response;
- Downstream service, queue, cache, or database status.

An outer success can contain an inner failure, and the final error does not identify the root cause by itself.

## 2. Isolate the First Failing Boundary

- **When a trace identifier is available:** Follow the trace from the entry span toward downstream spans to locate the **first failing boundary** where observed output diverges from expected output. Capture parent/child operations, timestamps, status fields, and a minimal redacted excerpt.
- **When no trace identifier is available:** Use a bounded client Network capture, narrow time-window log correlation, and comparison against a healthy sibling request across route, method, identity class, validated parameters, deployment version, data state, and timing. Label the conclusion as **lower confidence**, state what could not be correlated, and never invent a trace relationship.

Stop once the first evidence-backed divergence is proven; downstream errors are consequences until proven otherwise.

## 3. Classification & Output

Classify the root cause into one of: `routing`, `authentication or authorization`, `parameter or validation`, `application code`, `data state or data integrity`, `downstream dependency`, `deployment or version skew`, or `infrastructure`.

Report:
1. **First failing boundary** (component/transition and exact divergence);
2. **Evidence** (redacted trace, network, log, or healthy-request diff);
3. **Root-cause classification** (category, confidence, and supporting facts);
4. **Verified and unverified** (checked vs open layers);
5. **Next step** (smallest safe confirmation or `00bot-gate` `repair` handoff, noting any required authorization).
