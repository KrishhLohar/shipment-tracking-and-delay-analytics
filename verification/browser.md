# Browser walkthrough

Opened the loopback dashboard at the fixture cutoff, 2026-11-23 11:00 UTC. The dashboard displayed 50% on time (one of two eligible deliveries), one open overdue shipment and one late delivery. The shipment table displayed 30 late minutes for DEMO-B.

Opened DEMO-B and observed the 09:40 UTC hub scan followed by the 10:30 UTC delivery. Opened the linked import and observed the original source records, the SHA-256 digest and the duplicate disposition. HTTP integration tests exercise upload, quarantine, concurrent repeat submission and filtering.

The [dashboard screenshot](dashboard.jpg) includes the fixture metrics and the booking-day cohort control.

Uploaded the synthetic import review fixture through the browser file picker. The receipt showed zero accepted, one duplicate and one quarantined row. The batch showed the missing-offset reason and the preserved source payload. The report still showed one of two deliveries on time. [Import quarantine screenshot](import-quarantine.jpg)
