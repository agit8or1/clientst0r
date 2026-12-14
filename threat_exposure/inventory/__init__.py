"""Unified technology inventory (119.5; spec sections 2, 4, 6 and 7).

The inventory turns what Clientst0r already stores into one normalized,
customer-scoped list of "which product and version, on which asset or
service, from which source": `InventoryObservation` rows (119.2 tables).

* `collectors` - one writer per existing source: documented assets, external
  services, business applications and cloud services (manual documentation is
  a first-class source), the RMM device and software inventory, device
  management (MDM) devices and apps, network controllers (UniFi, Omada,
  Grandstream) and network configuration backups (firmware). Writers read
  stored rows only: no outside call, nothing is scanned.
* `writer.apply` - the single writer of `InventoryObservation` rows: product
  strings resolved through the 119.3 catalog (`resolve_many`, fuzzy matches
  never set a product), unmatched strings to the review queue, append-only
  supersession, batched writes with a flat number of queries.
* `identity` - consolidation of one customer asset across sources on strong
  keys only (serial, hardware UUID, MAC, RMM / MDM / Intune ids, explicit
  device links), never across customers, never on IP address or host name.
* `ownership` - source records whose customer is unresolved go to the
  `OwnershipReview` queue and write nothing for any customer.
* `conflicts` - sources that disagree on a version are both kept, marked
  conflicting, explained and given a verification task.
* `runner` - the `ti_inventory` task (incremental by source sync time) and the
  manual refresh request.
* `queries` - the reads behind the pages (one query per block, scoped).
"""
