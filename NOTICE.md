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
  Cơ sở dữ liệu quốc gia về pháp luật (Bộ Tư pháp). Since 0.4.0 a pack also keeps the "Bãi bỏ" (repealed by)
  relationships that no change event accounts for, as `document_links.parquet`: two pack document ids and the
  relationship's name per row.
- `tmquan/thuvienphapluat-vn-vbpl` (Hugging Face; ViLeOn's corpus), read only by `pack build --texts` (0.4.0) at a
  pinned commit. The dataset card licenses its metadata under CC BY 4.0 and says the document bodies are ©
  thuvienphapluat.vn (THƯ VIỆN PHÁP LUẬT). The build reads each row's `id` and `vn_text` in memory: the header of a
  text (its number, issue date, type and issuer) to find the text of an amending act that has none by id, and the
  amending documents' texts to parse them. It keeps only what it derives from them: the changed units' numbers
  (article, clause, point) and the number of the amending act's article that made the change, the operation codes
  (`amended`, `added`, `repealed`, `wording`), dates (when a change takes effect, and `uncertain_from`, the earlier
  date where the text's own effect date and the metadata's differ), pack document ids, change ids, the parser's method
  name and three flags (`attached`: a unit of a regulation issued with the document; `narrowed`: a change that covers
  part of the unit only; `evidence_only`: a change no document-level event links), and for each amending pair a status
  code (`parsed`, `partial`, `no_items`, `no_text`, `unresolved`) and its count of changes. No text, sentence,
  heading, title or header fact from the bodies is written to a pack (`article_events.parquet`,
  `amendment_parses.parquet`; `pack publish` and `pack gate` check every value's form). The manifest names
  the commit, the checksum of every shard and this licence wording. The pack `vileon-2.0.0+vbpl-8977887+art-705ade5` holds these files
  and is published (below).

## The published packs

The packs `vileon-2.0.0+vbpl-8977887` (0.3.2) and `vileon-2.0.0+vbpl-8977887+art-705ade5` (0.4.0, with the article files and
the document links) are published on the GitHub Releases of https://github.com/hoangtuanvu/vn-legal-validity, so that
`pack pull` installs them without a build. Each is a database adapted from the datasets above and is shared under
CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/):
- ViLeOn 2.0.0 by Khac-Hoai Nam Bui and Quan Tran Minh (https://github.com/tmquan/ViLeOn, commit 97c140d), CC BY 4.0;
- `th1nhng0/vietnamese-legal-documents`, revision 8977887
  (https://huggingface.co/datasets/th1nhng0/vietnamese-legal-documents), CC BY 4.0; source vbpl.vn;
- for the article files of `vileon-2.0.0+vbpl-8977887+art-705ade5` only: `tmquan/thuvienphapluat-vn-vbpl`, revision 705ade5
  (https://huggingface.co/datasets/tmquan/thuvienphapluat-vn-vbpl), whose card licenses its metadata under CC BY 4.0;
  the document bodies are © thuvienphapluat.vn and no text of theirs is in the pack.

Changes made: the datasets' document metadata is matched and normalized, and each document's validity state,
successors and change events are derived from it; for the article files, the rules parser reads the amending
documents' bodies and keeps only what changed (the values listed above). The packs hold metadata only (numbers,
titles, issuers, dates, states, relations, article numbers, operation codes, ids): no text from the documents'
bodies, no evidence sentences and no article headings. Each manifest names its sources and the checksums of the
files it was built from. They are provided as is, without warranty.

Nothing here is legal advice.
