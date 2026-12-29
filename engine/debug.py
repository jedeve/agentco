"""What the Debug window calls each thing the model is asked to do. The calls themselves are kept by World.complete()."""

# The moments in which somebody speaks (the modes of World.speak)
MODES = {
    "reply": "Answers you", "callback": "Answers you later", "deliver": "Keeps a promise", "miss": "Missed a promise", "stall": "Too busy to answer now",
    "react": "Reacts to a colleague", "group": "Joins in", "chatter": "Small talk or work talk", "nudge": "Breaks the silence", "opening": "Opens a channel",
    "greeting": "Says good morning", "signoff": "Says goodbye for today", "ping": "Asks you something", "whisper": "Tells you something in private",
    "calendar": "Comes out of a meeting", "report": "Reports news", "share": "Shares a link", "arc": "Personal storyline", "ritual": "Starts a ritual",
    "ritual_answer": "Joins a ritual", "holiday": "Talks about a holiday", "sicknote": "Calls in sick", "relay": "Lets you know something",
    "meeting": "Speaks in a meeting", "meeting_boss": "Answers you in a meeting", "meeting_call": "Calls you into a meeting",
    "meeting_idea": "Considers calling a meeting", "project_ask": "Needs your decision", "hr_post": "HR announcement", "welcome": "Introduces themselves",
    "paytalk": "Talks about pay", "farewell": "Says farewell", "news": "Hears news about themselves", "teamnews": "News about their team",
}


def mode_name(mode: str) -> str:
    return MODES.get(mode, mode.replace("_", " ").capitalize())
