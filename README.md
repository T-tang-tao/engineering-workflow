# Engineering Workflow 0.3.0 (pilot)
Independent project Skills and a dependency-free Python CLI for version-based, multi-machine Git collaboration. This release candidate is suitable for disposable, trusted pilot repositories, **not production use**. See [PILOT-GUIDE.md](PILOT-GUIDE.md) for exact setup, workflow and constraints, [ROADMAP.md](ROADMAP.md) for remaining gates, and TEST-RESULTS.txt for locally executed tests.

```sh
python3 eng.py --help
python3 -m unittest discover -s tests -v
python3 install.py --repo /path/to/disposable/repo
```

No dependencies are installed automatically, no remote rules are changed, no production repository is modified. Optional CI is a reviewable template, not a deployed guard. Skills are installed per project; native marketplace distribution is not included. This package extends the V0.2 remote registry/claim protocol (schema 1).
