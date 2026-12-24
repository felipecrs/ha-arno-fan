# ha-arno-ultimate

A Home Assistant custom integration (domain `arno_ultimate`), held to the same standards as an integration in Home Assistant Core.

## Conventions

Follow the Home Assistant developer docs, and prefer what they recommend now over older patterns, even ones already in this code:

- [Code style](https://contributors.home-assistant.io/core/development/style/), [type hints](https://contributors.home-assistant.io/core/development/typing/) and [writing tests](https://contributors.home-assistant.io/core/development/tests/)
- The [integration quality scale rules](https://contributors.home-assistant.io/core/quality-scale/rules/), as best practices: custom integrations have no tier
- [Publishing a custom integration](https://contributors.home-assistant.io/marketplace/guides/integrations/) in the Marketplace
- The [integration page structure](https://contributors.home-assistant.io/writing/reference/integration-page/) and the [documentation style guide](https://contributors.home-assistant.io/writing/reference/style/), for README.md
- The [developer blog](https://contributors.home-assistant.io/blog/), for new APIs and deprecations
- The [radio frequency entity](https://contributors.home-assistant.io/core/entities/radio-frequency/), for how to send and receive signals

## Docs

README.md is for users: the Marketplace shows it on the page of the integration. Put anything for contributors in CONTRIBUTING.md.

- Use GitHub alerts (`> [!NOTE]`, `> [!TIP]`, `> [!IMPORTANT]`, `> [!WARNING]`) and tables where they help a reader skim, even though the style guide says to avoid tables. Both GitHub and the Marketplace render them. Keep each alert to one paragraph: the Marketplace joins paragraphs and drops lists inside an alert.
- Wrap parts that only make sense on GitHub, like the logo and the install badge, in `<!-- ha-marketplace:exclude-start -->` and `<!-- ha-marketplace:exclude-end -->`.

Docs and code comments describe how things are and how to work, not how they got there. Leave out history (where code came from, what changed when), pending work, and versions that already live in a file, such as dependency pins and the minimum Home Assistant version in `hacs.json`. Those belong in commit messages, pull requests and release notes. Behavior users rely on, such as the waits and limits, stays in README.md.

## The fan

The fan reports nothing back, so only a real fan shows how it behaves. `command.py` describes the radio protocol, `models.py` holds what can differ from one fan to another, such as the button codes and the waits, and `controller.py` the state the fan is expected to be in.

- The encoder reproduces the timings a Broadlink RM4 Pro learned from the remote, including which half of a bit comes first. `tests/fixtures/learned_codes.json` has those codes. Don't tidy the timings without trying the result on a fan.
- Every button but sleep toggles or steps, so a press sent for nothing changes the state. Check that it is still needed right before sending it.

## Checks

Before committing, run the checks in [CONTRIBUTING.md](CONTRIBUTING.md).
