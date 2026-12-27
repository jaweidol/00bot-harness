# Decision gaps before implementation

Inspect the existing entry points, tests, contracts and decisions first. List confirmed facts with anchors, reversible defaults and unresolved choices separately. Do not ask the user to repeat facts or approve routine local choices.

Rank open choices by impact on data, compatibility, external actions and reversibility. Ask only the highest-impact question, with a recommendation and the consequence of the alternative. Example: for partial refunds, establish the cumulative cap before discussing the interface. Stop when no answer would change scope, correctness, authority or cost.

Return a compact decision log: choice, authority (user, existing contract or assumption), reason, affected checks, unresolved blocker. Carry it into a goal or proposal only when requested. At handoff compare actual behavior with these decisions; surface deviations and reasons. Do not implement, write files or advance lifecycle facts.
