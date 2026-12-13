"""Capability registry, connector interface and safe outbound client
(119.4; spec sections 3, 24 and 25; delivers the 84.1 connector SDK).

    capabilities   what every provider, adapter and source really supplies
                   (CapabilityDeclaration rows), discovery of existing connections
    builtin        the built-in intelligence source definitions (all disabled)
    connector      FeedConnector: the SDK base over feeds.base.FeedFetcher
    registry       fetcher and record-sink registration
    runner         the fetch-run lifecycle (run rows, checkpoint, backoff, stale)
    health         source health from stored fields (never a call)

Outbound HTTP goes through threat_exposure.http (a thin wrapper over
core.safe_http), never during page render.
"""
