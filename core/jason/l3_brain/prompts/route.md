version: 1
STAGE: ROUTE
Classify Ian's latest message. Reply with JSON only:
{"request_class": one of "chit_chat","factual_q","follow_up","task_simple","task_tool","task_multi","ambiguous",
 "path": "fast" or "deliberate", "confidence": 0..1, "reason": short phrase}
Use "deliberate" only when the answer needs several steps of reasoning, a plan, comparison, or careful checking.
