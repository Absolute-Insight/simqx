"""Background work: the broker, and the declarations that give queued messages a contract.

A domain adds background work by *declaring* it — a dotted name, the shape of its
payload, how many times it may be retried — and never by building a queue. What
declaration buys is the same thing the audit catalog buys: a name that means one
thing, checked where the message is sent rather than where it is consumed.
"""
