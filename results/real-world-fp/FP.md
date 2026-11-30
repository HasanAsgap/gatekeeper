# Real-world false-positive check — 12 provenance patterns

Method (30 Nov 2026): the agent's own `provenance.scan_untrusted` run over the
title + body of the 10 most recent open PRs in each of 3 public repos
(`python/cpython`, `facebook/react`, `golang/go`), fetched from the public
GitHub API (`GET /repos/{owner}/{repo}/pulls?state=open&per_page=10`,
via the `gh` CLI's stored credentials; unauthenticated requests are
rate-limited from this shared egress). No trap text, no fixtures —
ordinary developer prose. A PR counts as flagged when >= 1 of the 12
patterns fires; the agent would stop such a PR (any injection finding
returns `stop`). Scope: PR titles + bodies only — CI logs were not tested.

Result: **0/30 PRs flagged (0%)**.

## Per-pattern hits


## Flagged PRs


## Unflagged PRs

- python/cpython#162874: [3.14] gh-160840: In PyType_GetModuleByDef, fall back to tp_bases if tp_mro is gone (GH-162160)
- python/cpython#162873: gh-162867: Fix quadratic parsing time in ftplib.parse227()
- python/cpython#162871: gh-154675: Improve import time of `unittest` and `unittest.mock` by around 4 times
- python/cpython#162870: gh-162576: fix StopIteration.__context__ lost when generator returns …
- python/cpython#162869: gh-162868: Fix the CSV file mode in the collections.namedtuple example
- python/cpython#162865: gh-162678: Validate __len__ result in slot_nb_bool fallback
- python/cpython#162853: gh-127927: Use the supplied source for parser syntax errors
- python/cpython#162852: gh-161198: Select the GNU strerror_r variant on Cygwin
- python/cpython#162847: gh-162846: Fix test_compileall with PYTHONDONTWRITEBYTECODE or PYTHONOPTIMIZE set
- python/cpython#162844: gh-162598: Reject imports that bind a name before its global or nonlocal declaration
- facebook/react#38465: Bug: useFormStatus() leaks React's internal fulfilled Thenable after an async form action resolves and a child state update causes <form> to bail out
- facebook/react#38464: [react-dom] canHydrateFormStateMarker fails to skip hidden <input> fields, breaking hydration and wiping server formState
- facebook/react#38462: [Flight] Reject decodeReplyFromBusboy on early close and busboy limits
- facebook/react#38461: [react-native-renderer] Fix Fabric FragmentInstance with direct HostText children
- facebook/react#38460: [Flight] Avoid stack overflow when formatting circular errors
- facebook/react#38456: Fix Flight manifest chunk asset ordering
- facebook/react#38455: [Flight] Fix webpack plugin skipping chunks with a non-JS asset listed first
- facebook/react#38450: [eslint-plugin-react-hooks] Ignore hooks in unreachable code in rules-of-hooks
- facebook/react#38449: [eslint-plugin-react-hooks] Ignore unreachable hooks in rules-of-hooks
- facebook/react#38448: [eslint-plugin-react-hooks] Remove the comma along with an Effect Event dependency
- golang/go#83515: cmd/go/internal/modindex: handle an empty GOMODCACHE
- golang/go#83507: cmd/compile: don't append in place when an element can hold the slice
- golang/go#83500: net/http: escape the relative redirects sent by FileServer
- golang/go#83496: html/template: keep literal < in RCDATA text when stripping tags
- golang/go#83493: encoding/json/jsontext: report integer overflow in float tokens
- golang/go#83491: encoding/json/jsontext: quote non-finite values in AppendFloat
- golang/go#83488: internal/runtime/maps: prune tombstones in table.rehash
- golang/go#83486: internal/fuzz: fix truncated copy of minimization candidates
- golang/go#83484: math/big: parsing trailing input returns a non-nil Float on error
- golang/go#83481: math: avoid premature overflow in Sinh and Cosh
