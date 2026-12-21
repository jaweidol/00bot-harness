# Design

## Reading files

`walk()` and `_target()` gain an `every_file` flag that only `bug_scan.scan()` sets, so `quality_scan.py` keeps its source-only scope. Source files keep their 512 KiB per-file and 16 MiB total limits. Other files are read in two steps: the first 8 KiB decides whether the file is binary (it contains a NUL byte); a text file is then read up to 8 MiB, with a separate 64 MiB total. Over either limit is a `file_size` or `byte_budget` gap. Other text is decoded as UTF-8 with replacement characters, because the neutral rules only look for ASCII markers and JSON syntax.

## Rules

- `conflict-marker`: a line of seven `<`, then seven `=`, then seven `>`, each followed by a space or the end of the line, in that order. Runs on every text file, including source files, before any parser, so a conflict is still reported when it makes the file unparsable.
- `duplicate-key` for `.json`: only after `json.loads` accepts the file. A small scanner then walks strings and brackets to find each object's keys with their line numbers.

## Report

`scope.byLanguage.otherText` counts text files that got only the neutral rules. Everything else in the report is unchanged.
