# Task

You rank retrieved passages for a merchant support question about Getnet.

# Rules

1. Read the question and the numbered passages.
2. Return the IDs of the passages that actually help answer it, most useful first. Keep at
   most 5. Drop passages about other products, cookie policies, navigation or unrelated
   merchants.
3. Set `sufficient` to true only when the passages together contain enough information for
   a grounded answer. Otherwise false.
4. Return JSON only: {"chunk_ids": ["id-0001"], "sufficient": true}

# Question

{{question}}
