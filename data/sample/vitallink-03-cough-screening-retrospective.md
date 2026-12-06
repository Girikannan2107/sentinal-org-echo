# Cough screening trial — retrospective

> SAMPLE DATA — fictional.

## Status
Stopped. The AI cough screening feature was abandoned in February 2026.

## Goal
Flag possible tuberculosis from cough sounds recorded by the wearable.

## What we tried
A six-week trial in two PHCs with a cough classifier trained on 1,200 labelled clips.

## Why we stopped
Accuracy in real wards was 61%, far below the 85% the district TB unit needed. Background noise from fans, generators and crowded waiting rooms caused most of the false positives. This was a technical failure, not a funding one.

## What worked
The recording firmware and the consent flow for patients worked well.

## What failed
The classifier did not cope with noisy clinic audio.

## Lessons
- Test machine learning models on audio from the real environment before building features around them.
- Agree the accuracy bar with the clinical partner at the start.

## Reusable assets
1,200 labelled cough clips (consented and anonymised) and the audio recording firmware.

## What might make it viable now
A noise-robust audio model trained on clinic recordings.

## Contact
Vignesh Kumar, VitalLink hardware lead.
