"""Identity, endpoint, email and cloud categories (118.7, 118.8, 118.10,
118.11): capture, pre-fill from records Clientst0r already holds, and the
mapping to scoring-engine inputs.

* ``capture``   - area definitions, saving a control answer (audited, with an
                   observation), the not-applicable rules, applying pre-fill
                   proposals without overwriting a technician's answer;
* ``prefill_*`` - one module per area; each reads local records only (synced
                   Microsoft 365 data, RMM devices, MDM devices, stored DNS
                   discovery results, documentation) and never calls out;
* ``engine_map`` - the engine inputs these rows produce.
"""
