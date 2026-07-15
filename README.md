---
name: ios-explorer
description: Autonomously explore iOS app screens and produce page topology, page lists, and feature documentation.
---

# iOS App Exploration

Explore all safely reachable app screens and record the navigation relationships between them.

## Responsibilities

- AI: observe screens, identify known and new pages, name and describe pages, choose the next actions, and summarize features.
- Python: capture screenshots and the element tree, execute AI actions in order, record pages and transitions, and generate topology and page documents.

Python does not identify pages or choose actions automatically. AI may provide one or more actions per round.

## CLI

From the repository root:

```bash
python3 skills/ios-explorer/scripts/explorer.py run \
  --session <session_id> \
  --bundle-id <bundle_id> \
  --wda-url <wda_url>
```

The first run requires `--bundle-id` and `--wda-url`. Continue the same session with:

```bash
python3 skills/ios-explorer/scripts/explorer.py run --session <session_id>
```

Repeat the command until it returns `completed`. When it returns `need_ai_input`, read
`request_path` and write the answer to `answer_path`.

For one-step debugging of the currently open page, without launching the app or executing actions:

```bash
python3 skills/ios-explorer/scripts/explorer.py run \
  --session <session_id> \
  --inspect
```

`--inspect` requires an existing WDA session. After AI writes the answer, it returns
`debug_completed` and ignores all actions.

## Each Round

Based on the current screenshot, element tree, compact `known_pages` progress, and `last_actions`:

1. Describe the current page.
2. Decide whether it is an existing page.
3. For a new page, provide a unique, stable `page_name`; for an existing page, reuse its `page_id` and name.
4. Batch consecutive actions that can be completed from the current page, or finish the exploration.

Keep the explanation short and evidence-based:

- `known`: what is confirmed from the screenshot, element tree, and known-page progress.
- `reason`: why this batch is the best next step. Prefer the main flow and avoid exhaustive control exploration. Test data may be created, modified, or deleted.
- `goal`: what the actions are intended to verify or complete.
- `stop_reason`: why exploration can stop when `decision` is `finish`; otherwise `null`.

## Page Identity

Content changes, scroll position, keyboard state, menus, alerts, and ordinary editing states usually remain the same page. Explore one representative item from repeated list items. Prefer complete create, read, update, and delete flows when safe.

## Answer Format

```json
{
  "protocol_version": 6,
  "request_id": "<copy exactly>",
  "answer_type": "page_step",
  "payload": {
    "page": {
      "is_known": false,
      "page_id": null,
      "page_name": "reminder_list",
      "description": "Page description used to compare against screenshots"
    },
    "known": "This is the reminders list; the new-list entry point has not been explored.",
    "decision": "act",
    "actions": [
      {
        "type": "input",
        "locator": "input_list_name",
        "text": "Codex List",
        "target_locator": null,
        "reason": "Enter the required list name."
      },
      {
        "type": "tap",
        "locator": "btn_green",
        "text": null,
        "target_locator": null,
        "reason": "Choose a non-default color to verify color settings."
      },
      {
        "type": "tap",
        "locator": "btn_done",
        "text": null,
        "target_locator": null,
        "goal": "Submit and finish creating the new list."
      }
    ],
    "stop_reason": null
  }
}
```

- `decision` is `act` or `finish`.
- For `act`, `actions` must contain at least one action. Python executes them in order and stops the batch on the first failure.
- For `finish`, `actions` must be `[]` and `stop_reason` is required.
- Action types: `tap`, `input`, `long_press`, `swipe_left`, `swipe_right`, `swipe_up`, `swipe_down`, and `drag`.
- Use a `locator` from the current element tree. Inputs require `text`; drags require `target_locator`.
- All actions in a batch must be executable from the current page. Do not reference locators that only appear after an earlier action.
- Batch all current-page locators when later actions do not depend on a new screenshot or new controls. This includes filling fields and then tapping Done/Save.
- Complete the business flow first: fill required fields and put Done, Save, or Create last. Confirm the save before entering secondary Edit Details or More flows.
- Wait for the next round only when the next decision requires a new page, screenshot, or locator.

Choose `finish` only after all safe, reachable entry points have been explored and every visited page has a name.

## Outputs

Python generates:

- `docs/topology.md` and `docs/topology.json`: page topology.
- `docs/topology.html`: interactive visual topology.
- `docs/pages.md` and `docs/pages.json`: page list.

AI uses the page, topology, and action-history data to write:

- `docs/functions.md`: feature entry points, related pages, workflows, and verification results.

Show `topology.md`, `pages.md`, `topology.html`, and `functions.md` to the user at the end.
