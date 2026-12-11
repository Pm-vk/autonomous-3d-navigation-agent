# Autonomous 3D Navigation AI Agent

The agent plans routes through bounded 3D scenes. A tool-capable model
chooses actions, and deterministic code checks every route, computes metrics
and ranks up to three distinct candidates.

## Configure a provider

Set the values from [`.env.example`](.env.example) in the agent process
environment. If you keep them in a local `.env`, keep it ignored by Git and
load it with your deployment environment or a trusted dotenv loader.
The current Python interface does not load dotenv files automatically.

| Provider | Configuration |
| --- | --- |
| OpenAI-compatible | Set `LLM_PROVIDER=openai`, `LLM_MODEL` and `LLM_API_KEY`. Set `LLM_BASE_URL` for a custom endpoint. |
| Ollama | Set `LLM_PROVIDER=ollama` and `LLM_MODEL` to a local tool-capable model. The default base URL is `http://localhost:11434/v1`. |
| Gemini | Use the OpenAI-compatible provider with the settings below and supply a Gemini API key locally. |

```dotenv
LLM_PROVIDER=openai
LLM_MODEL=gemini-3.8-flash
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
LLM_API_KEY=
LLM_TIMEOUT=60
```

Choose a tool-capable model available to your Google API project. The adapter
reads the `LLM_*` settings, so variables such as `OPENAI_API_KEY` and
`OPENAI_BASE_URL` do not override them. If your process already has
`LLM_*` variables, ensure the launcher supplies the intended values.
Gemini tool-call signatures are replayed on their original calls and stay
out of logs. [Google OpenAI compatibility](https://ai.google.dev/gemini-api/docs/openai)
and [thought signatures](https://docs.cloud.google.com/gemini/platform/models/capabilities/thinking/thought-signatures).

See [Phase 3](docs/PHASE_3.md) for Python usage, tool definitions and
architecture. See [Phase 2](docs/PHASE_2.md) for the planning engine,
benchmarks and limitations.

## Test offline

```sh
python3 -m unittest discover -s tests -q
```

Installing `jsonschema` enables schema checks within the integration tests.
