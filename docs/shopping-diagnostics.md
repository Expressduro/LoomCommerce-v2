# Shopping diagnostics

Run the preview with the configured web search enabled. To follow an interaction in PowerShell use

    Get-Content .\data\logs\shopping.log -Tail 25 -Wait

Match the turn identifier across memory, intent, filters, cache, source, tool, knowledge, response and learning. Voice timing also includes the conversation number. The response duration measures agent work. Browser, database commit and audio playback may add time. Log files rotate at 2 MB with three previous files. Keep them private.

A cache hit can skip external calls. A store with no verified match did not supply enough evidence to satisfy every filter. An unavailable store may have shown a maintenance page. Search links are shortcuts and never count as verified matches. Searches may consume multiple web provider credits. Repeated searches reuse recent results for five minutes. The current conversation keeps up to 15 recent listing snapshots for up to 30 minutes of selection lookup. New chat starts fresh. Product data is separate from admin-approved policy knowledge.
