"""Reference model host: predictive models served over the `ric-model/v1` HTTP contract.

This package stands in for models that a data-science team deploys *outside* the copilot (SageMaker, Azure ML,
Databricks Model Serving, a container on Kubernetes, ...). It is deliberately independent of the copilot: it never
imports `retail_insights_copilot`, reads its own copy of the training data, and is reached only over HTTP. The
copilot registers each model's endpoint in its model registry (admin screen) and calls it through the contract in
docs/model-contract.md.

Models are fitted from the data when the host starts (no pickled artefacts): small, explainable statistical models
whose coefficients, fit statistics and limitations are reported in each model's descriptor.

Run:  uv run python -m model_host.server       (http://127.0.0.1:8201/models)
"""
