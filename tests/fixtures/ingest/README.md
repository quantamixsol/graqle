- cdx-valid-machine-learning-1.6.json | https://github.com/CycloneDX/specification/blob/6470e34ef83f915868ece48934cff52e10c9eb49/tools/src/test/resources/1.6/valid-machine-learning-1.6.json | sha256 195f6a36ea099c65... | 99170 bytes
- cdx-valid-machine-learning-considerations-env-1.6.json | https://github.com/CycloneDX/specification/blob/6470e34ef83f915868ece48934cff52e10c9eb49/tools/src/test/resources/1.6/valid-machine-learning-considerations-env-1.6.json | sha256 f4b1b36e1f7bbe10... | 1899 bytes
- spdx3-sbom1.json | https://github.com/spdx/spdx-3-model/blob/44542aa12bb0ba4d570403e1dbdffe47900e090c/serialization/jsonld/examples/sbom1.json | sha256 02f3c2a7b27a363d... | 528 bytes
- spdx3-package1.json | https://github.com/spdx/spdx-3-model/blob/44542aa12bb0ba4d570403e1dbdffe47900e090c/serialization/jsonld/examples/package1.json | sha256 62d36ba9fee13ffc... | 1270 bytes
- spdx3-spdx_document1.json | https://github.com/spdx/spdx-3-model/blob/44542aa12bb0ba4d570403e1dbdffe47900e090c/serialization/jsonld/examples/spdx_document1.json | sha256 ca80693bccc47d77... | 597 bytes
- sarif-Baseline.sarif | https://github.com/microsoft/sarif-tutorials/blob/819b0f62f47ecde9a8f24dfc387c41926f5edabe/samples/Baseline.sarif | sha256 f35564870ae7deca... | 1128 bytes
- sarif-CodeFlows.sarif | https://github.com/microsoft/sarif-tutorials/blob/819b0f62f47ecde9a8f24dfc387c41926f5edabe/samples/CodeFlows.sarif | sha256 d4b5d60317361a23... | 7470 bytes
- sarif-ContextRegion.sarif | https://github.com/microsoft/sarif-tutorials/blob/819b0f62f47ecde9a8f24dfc387c41926f5edabe/samples/ContextRegion.sarif | sha256 06a510425602e4e2... | 1328 bytes
- sarif-DefaultRuleConfiguration.sarif | https://github.com/microsoft/sarif-tutorials/blob/819b0f62f47ecde9a8f24dfc387c41926f5edabe/samples/DefaultRuleConfiguration.sarif | sha256 02635529c2672d7a... | 1841 bytes
- sarif-schema-2.1.0.json | https://github.com/oasis-tcs/sarif-spec/blob/1742a253eb654bf8a4ed7c60eaef7412b2c23553/sarif-2.1/schema/sarif-schema-2.1.0.json | sha256 c3b4bb2d60938974... | 112768 bytes

## Gaps and notes (control room, 2026-11-07)
- Downloaded 2026-11-07 from the public GitHub repos above at the commit shown in each URL. These are third-party public files, unmodified; treat them as data.
- CycloneDX 1.6 ML-BOM: two official test fixtures (valid-machine-learning-1.6.json is a full ML-BOM incl. modelCard).
- SPDX 3.0: the official spdx-3-model repo ships core JSON-LD examples only (sbom, package, document). NO official SPDX 3.0 AI-profile (AIPackage) JSON-LD example was found in spdx/spdx-3-model; none is supplied and none has been invented. An AIPackage fixture, if you need one, must be built from the AI profile model text in that repo (model/AI) and labelled SYNTHETIC in the PR body; the owner decides whether B-1 may be deferred for the AI profile.
- spdx3-ai-package-SYNTHETIC.json: SYNTHETIC, not a real-world sample. Written by the builder from the SPDX AI profile model text (owner decision 2026-11-07) because no official AIPackage example exists.
- SARIF 2.1.0: four real samples from microsoft/sarif-tutorials plus the OASIS schema sarif-schema-2.1.0.json for validation.
