# VitalLink — Cohort 4 kickoff review

> SAMPLE DATA — fictional startup, people and numbers.

## Summary
VitalLink builds low-cost vitals monitoring kits for rural primary health centres (PHCs). Each kit has a wearable pulse oximeter and a blood-pressure cuff that send readings over LoRa to a gateway in the PHC. The gateway forwards the readings to the cloud over a GSM modem.

## Goals for the cohort
- Pilot in 5 PHCs in Erode district by December 2025.
- Reach 95% data completeness (the share of expected readings that reach the dashboard).

## Decision
We decided to use LoRa radios between the wearables and the gateway instead of Wi-Fi, because PHC buildings have no reliable Wi-Fi and LoRa reaches across the whole campus.

Alternatives considered: a Wi-Fi mesh, and Bluetooth with a phone as relay.

## Team
Founder: Dr. Sara Joseph. Hardware lead: Vignesh Kumar. Mentor: Dr. Arun Prakash.
