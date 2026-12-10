# Notices

Code: Apache License 2.0 (LICENSE).

## Vendored code

- `src/vn_legal_validity/vendor/vnlegal_text.py`: from ViLeOn (https://github.com/tmquan/ViLeOn), commit
  97c140d03b0663bcd3339107608f69feb137d9d5 (tag v2.0), Apache License 2.0, Copyright tmquan.

## Data used to build packs (not in this repository)

- ViLeOn 2.0.0 knowledge graph (https://github.com/tmquan/ViLeOn): CC BY 4.0. Its documents table is metadata from
  `tmquan/thuvienphapluat-vn-vbpl` (metadata CC BY 4.0; source thuvienphapluat.vn). Change-event evidence sentences
  are quoted from document text: they go into local packs only (`--evidence`), never into a distributed pack until
  the release review decides.
- `th1nhng0/vietnamese-legal-documents` (Hugging Face), metadata and relationships, CC BY 4.0; source vbpl.vn,
  Cơ sở dữ liệu quốc gia về pháp luật (Bộ Tư pháp).

## The published pack

The pack `vileon-2.0.0+vbpl-8977887` is published on the GitHub Releases of
https://github.com/hoangtuanvu/vn-legal-validity, so that `pack pull` installs it without a build. It is a database
adapted from the two datasets above and is shared under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/):
- ViLeOn 2.0.0 by Khac-Hoai Nam Bui and Quan Tran Minh (https://github.com/tmquan/ViLeOn, commit 97c140d), CC BY 4.0;
- `th1nhng0/vietnamese-legal-documents`, revision 8977887
  (https://huggingface.co/datasets/th1nhng0/vietnamese-legal-documents), CC BY 4.0; source vbpl.vn.

Changes made: the two datasets' document metadata is matched and normalized, and each document's validity state,
successors and change events are derived from it. The pack holds metadata only (numbers, titles, issuers, dates,
states, relations, article numbers): no text from the documents' bodies, no evidence sentences and no article
headings. Its manifest names both sources and the checksums of the files it was built from. It is provided as is,
without warranty.

Nothing here is legal advice.
