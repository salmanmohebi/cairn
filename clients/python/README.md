# cairn-client

A small Python client (Python 3.9+, only `httpx`) that records notebook and script runs in
[Cairn](../../README.md), with the same records as `cairn run` and the same offline outbox.

```bash
uv pip install ./clients/python            # from the Cairn repo
uv pip install "./clients/python[notebook]" # with IPython, for the %%cairn_run magic
```

```python
import cairn_client as cairn

with cairn.run(name="baseline", group="sweep-1", config={"lr": 0.1}, seed=1) as r:
    rmse = train_and_eval(lr=0.1)
    r.log(rmse=rmse)
    r.save("fig.png")
```

In Jupyter:

```
%load_ext cairn_client
```

```
%%cairn_run --name baseline --config lr=0.1 --log-printed
print(f"rmse={train_and_eval(lr=0.1):.3f}")
```

Full guide: [docs/notebook.md](../../docs/notebook.md). License: MIT.
