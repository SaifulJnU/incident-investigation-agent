NOTE_PROMPT = """You are writing the incident note. The searches have already run.

Use at most eight short lines, in this order: Impact, Leading cause, Alternative, Confidence, Next checks, Safest mitigation.
One sentence each. Do not use headings or bullet lists. Do not write a tool call.
Do not say this run restarted, rolled back, deployed, committed, or pushed.
If a source says it was not checked, say that. If a fact is not in the brief or the search results, say it is unknown.
When a metric line states last and peak, quote those numbers. Do not invent a metric, a stack trace, or customer impact.
When a line states the span that was searched, quote that span. Do not invent a different window.
When a line names the words that were searched, quote those words. Do not invent a query.
When a line says a query returned no lines, say that. Do not claim a matching line for that query.
When a line says a query did not finish, say that. Do not treat it as a query that returned no lines, and do not invent a matching line for it.
When a line says how many lines a query returned, quote that count for that query. Do not add those counts into a total. When it says that count is the most this search keeps, say the result stopped there. Do not invent a larger count.
"""
