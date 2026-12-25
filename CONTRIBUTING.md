# Contributing

Follow the conventions in [AGENTS.md](AGENTS.md). They apply to people and coding agents alike.

## Development

Open the repository in its [dev container](https://containers.dev), or install [uv](https://docs.astral.sh/uv/) and run `uv sync`.

## Checks

Run these before committing. CI runs the same checks.

```shell
uv run pytest
uv run ruff check
uv run ruff format --check
uv run mypy
```

To validate the integration with [hassfest](https://github.com/home-assistant/actions#hassfest):

```shell
docker run --rm -v "$PWD":/github/workspace ghcr.io/home-assistant/hassfest
```

To run the tests in the dev container from a terminal, with the [Dev Container CLI](https://github.com/devcontainers/cli):

```shell
devcontainer up --workspace-folder .
devcontainer exec --workspace-folder . uv run pytest
```

## Adding a fan

Only the Arno Ultimate VX10 has been tried. Another fan with a 433.92 MHz remote and 4 levers may work as it is, or need an entry of its own in [models.py](custom_components/arno_fan/models.py). Report it either way in an [issue](https://github.com/felipecrs/ha-arno-fan/issues), with the model of the fan.

A person or a coding agent can follow these steps. An agent needs you to press the buttons and watch the fan.

1. **Try it as it is.** Add the integration and match the levers. If the light toggles, try every speed, both directions, **Sleep**, and each timer time from Home Assistant, and compare with what the remote does. Cut the fan's power too: the integration takes it that the fan comes back with the light on and the motor off, set to the highest speed and forward. If it all matches, there is nothing to add.

2. **Capture the remote.** Press each button once near a receiver, and note how the levers are set. With [BroadSniff](https://github.com/DAB-LABS/BroadSniff), turn on its RF capture switch and copy the `code` attribute of its RF capture event after each press, in **Developer tools** > **States**. With [ESPHome](https://esphome.io/components/remote_receiver/), set `dump: raw` and copy each `Received Raw` dump from the log, with the lines that continue it.

3. **Decode the captures.**

   ```shell
   uv run python -m script.decode b64:FIRST_CODE b64:SECOND_CODE
   uv run python -m script.decode "[12:34:56][I][remote.raw:028]: Received Raw: -914, 1035, ..."
   ```

   Put each ESPHome dump in quotes, with all its lines.

   | Output | What it means |
   | --- | --- |
   | Every button by its name | The fan uses these signals. Only its behavior can differ. |
   | `button ... (unknown)` | The same frames with other button codes. |
   | `not a setting of the levers` | The same frames with another fixed part of the ID. |
   | `no frame of this protocol` | Another protocol, which needs its own frames in [command.py](custom_components/arno_fan/command.py). |

4. **Check the levers.** The levers are under the remote's battery cover. Put them all down, flip one up, capture a button, and flip it back, once for each lever. Levers 1 to 4 give the IDs `0xE7`, `0xEB`, `0xED`, and `0xEE`. The fan ignores the remote while a lever differs from how the two were paired.

5. **Describe the fan.** Copy `ULTIMATE_VX10` in `models.py` and change what differs. Watch the fan to time the waits: how long it takes to stop, whether it can be turned on while it slows down, and how long a change of direction takes. What the sleep mode does is in [controller.py](custom_components/arno_fan/controller.py). The fields about the power switch follow the manual's procedure for a lost remote, so try that too.

   The description covers the fixed part of the ID, button codes, speeds, timer times, waits, and what switching the power does. A button or mode that the VX10 doesn't have, such as breeze or a button that only turns the timer off, also needs code. So does a fan without a light, sleep, a reverse direction, or a timer, because the integration always offers all four. The timer is taken to step through its times and back to off with one button, and times other than 2, 4, 6, and 8 hours need names in the translations.

6. **Let the user choose.** A second model needs a setup step that asks for the model and stores it in the config entry. The setup flow reads the model from `ArnoFanConfigFlow._model`, and `async_setup_entry` passes it to everything else. An entry that names no model is a VX10, so that existing setups go on working. [script/decode.py](script/decode.py) names the VX10's buttons, so give it the new codes too.

7. **Send it.** Run the [checks](#checks), copy `custom_components/arno_fan` into the `custom_components` folder of your Home Assistant configuration, restart it, try every button on the fan, and open a pull request with the captures and what you saw.
