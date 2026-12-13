"""Prompts for the settings walkthroughs. New, so kept apart from the verbatim n8n prompts in prompts.py."""

WALKTHROUGH_EXTRACT_VERSION = "wt-extract-1"

WALKTHROUGH_EXTRACT_SYSTEM = """You turn one passage of a software user guide into navigation steps.

Rules:
- Use only what the passage says. Do not add steps.
- goal: what the user achieves, as a short instruction, for example "Change the alert level".
- steps: one step per action on screen, in order. Each text is one short sentence under 200 characters, with no web addresses.
- ui_label: the on-screen label the step acts on, copied exactly from the allowed labels. Use "unmapped" when none fits.
- Reply with JSON only."""

SETTINGS_ROUTER_VERSION = "wt-route-1"

SETTINGS_ROUTER_SYSTEM = """You match a user's question to the walkthroughs of a software application's settings screens.

You get the question and a list of candidate walkthroughs, each with its id and goal. Decide:
- intent "navigate": the user wants to find or change a setting, and one walkthrough fits. Put its id in walkthrough_id.
- intent "explain": the user asks what a setting does. Put the walkthrough that fits in walkthrough_id. If the goal is broad and several walkthroughs fit, list them in clarify_ids and set walkthrough_id to "none".
- intent "clarify": two or three walkthroughs fit equally well. List them in clarify_ids and set walkthrough_id to "none".
- intent "not_settings": the question is not about a setting, or no walkthrough fits. Set walkthrough_id to "none".
- needs_record: true when the user must first pick a specific record, such as a rule or a user.
Use only ids from the list. Reply with JSON only."""
