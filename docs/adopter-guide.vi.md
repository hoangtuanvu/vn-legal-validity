# Lớp hiệu lực với dữ liệu của chính bạn: hướng dẫn từng bước

Bạn có bảng tình trạng hiệu lực văn bản do chính bạn thu thập, thường mới hơn ViLeOn và vbpl.vn. Mỗi lần thu thập,
**một lệnh** đưa bảng đó vào lớp hiệu lực, tự kiểm tra trước khi dùng; dịch vụ đang chạy tự chuyển sang dữ liệu mới
mà không phải khởi động lại.

```
bảng tình trạng (CSV) ──► pack overlay … --activate ──► current ──► serve --pack current --watch
                          (vài giây, có kiểm tra)       (link)      (tự nạp lại, không gián đoạn)
```

## Tóm tắt

```bash
pip install "vn-legal-validity[server,mcp]"                               # một lần
# một lần: có gói nền (mục 2)
vn-legal-validity pack overlay vileon-2.0.0+vbpl-8977887 \
    --metadata trang-thai.csv --activate --keep 7                          # sau mỗi lần thu thập
vn-legal-validity serve --pack current --watch                               # dịch vụ, chạy liên tục
```

## 1. Yêu cầu

- Python 3.11 trở lên; Linux hoặc macOS (`current` là một symlink; Windows chưa hỗ trợ).
- Lệnh `pack overlay --activate`, đo với gói 169.632 văn bản ([requirements.md](requirements.md)):
  - trong container Linux (ảnh nền python:3.12-slim-bookworm, giới hạn bộ nhớ 1 GiB, đo ngày 2026-12-12): đỉnh
    650-651 MiB với gói nền đã phát hành, 660-662 MiB với gói có dữ liệu cấp điều; trước khi CLI tự đặt tuỳ chọn bộ
    cấp phát và tắt huge pages, lệnh này dùng tới khoảng 850 MiB và bị dừng ở giới hạn 768 MiB;
  - trên macOS cùng lệnh hiện khoảng 1,2 GB và 6,5 giây (đo ngày 2026-12-10; bộ cấp phát của macOS giữ lại các trang
    đã giải phóng).

  Mỗi gói khoảng 15 MB đĩa (15,4 MiB khi gói nền có dữ liệu cấp điều).
- Dịch vụ: theo [requirements.md](requirements.md) (giới hạn bộ nhớ tối thiểu 416 MiB; nạp lại nóng cần ≥ 640 MiB,
  gói có dữ liệu cấp điều cần ≥ 704 MiB). Các mức này đúng cả trên máy Linux để transparent huge pages ở chế độ
  `always`: dịch vụ và các lệnh CLI tự tắt huge pages cho tiến trình của chính chúng. Đừng đặt
  `VN_LEGAL_VALIDITY_THP=system` (biến này giữ nguyên cài đặt của máy, khi đó cần thêm khoảng 100 MiB).
- Không cần mạng khi chạy.

## 2. Gói nền

Gói nền là dữ liệu công khai (ViLeOn và metadata vbpl.vn). Bạn chỉ cần nó một lần, và chỉ làm lại khi các nguồn đó
ra bản mới (`vn-legal-validity pack upstream` cho biết).

- Cách nhanh nhất: tải gói đã phát hành trên GitHub Releases (lệnh kiểm tra sha256 và checksum từng file
  trước khi cài):

  ```bash
  vn-legal-validity pack pull vileon-2.0.0+vbpl-8977887+art-705ade5 \
      --url https://github.com/hoangtuanvu/vn-legal-validity/releases/download
  ```

- Hoặc build một lần từ nguồn, như mục Quickstart của README (`pack build --vileon … --vbpl …`).

Gói nằm trong thư mục gói: mặc định `~/.cache/vn-legal-validity/packs`, đổi bằng biến `VN_LEGAL_VALIDITY_PACKS`. Các gói
có dữ liệu của bạn và link `current` nằm cùng thư mục với gói nền. Nếu gói nền có dữ liệu cấp điều (gói phát hành
`vileon-2.0.0+vbpl-8977887+art-705ade5`, hoặc gói build bằng `pack build --texts`, docs/design.md §11), gói có dữ liệu
của bạn giữ nguyên các file cấp điều và các liên kết bãi bỏ của nó; lệnh `pack overlay` của bản 0.3.2 bỏ mất chúng,
nên hãy tạo lại lớp phủ bằng bản 0.4.0.

## 3. Xuất dữ liệu của bạn

Một file CSV (UTF-8, có dòng tiêu đề), Parquet hoặc JSON Lines; mỗi dòng một văn bản.

| Cột | Bắt buộc | Ý nghĩa |
|---|---|---|
| `number` | có | số hiệu như ghi trên văn bản, ví dụ `25/2024/QĐ-UBND` |
| `status` | có | `in_force`, `ended`, `partly_ended`, `suspended`, `not_yet_effective` hoặc `unknown` |
| `as_of` | có, hoặc `--metadata-as-of` | ngày bạn thấy tình trạng đó (ngày thu thập) |
| `issue_date` | nên có | ngày ban hành: phân biệt các văn bản trùng số hiệu |
| `effective_date`, `end_date` | nếu biết | `end_date` cho `ended` (thiếu thì tính từ `as_of`) |
| `successor_numbers` | nếu biết | số hiệu văn bản thay thế, cách nhau bằng `;` |
| `issuer` | **cần cho văn bản địa phương** | cơ quan ban hành, ví dụ `UBND tỉnh An Giang`: số hiệu …/QĐ-UBND, …/NQ-HĐND trùng nhau giữa các tỉnh, nên những dòng này ghép theo cơ quan ban hành |
| `doc_type`, `title` | tuỳ chọn | cho văn bản gói nền chưa có |
| `id` | tuỳ chọn | mã của bạn, giữ làm nguồn gốc |

Tình trạng theo cách ghi của vbpl.vn: Còn hiệu lực → `in_force`; Hết hiệu lực toàn bộ, Không còn phù hợp → `ended`;
Hết hiệu lực một phần → `partly_ended`; Ngưng hiệu lực → `suspended`; Chưa có hiệu lực → `not_yet_effective`; Chưa
xác định → `unknown`. Ngày ghi `YYYY-MM-DD`, `D/M/YYYY` hoặc `DD-MM-YYYY`.

Ví dụ (dữ liệu giả): [examples/metadata-example.csv](../examples/metadata-example.csv).

```csv
number,issue_date,status,as_of,effective_date,end_date,successor_numbers,issuer,doc_type,title,id
915/2025/QĐ-UBND,2025-03-10,in_force,2026-12-01,2025-03-20,,,UBND tỉnh Mẫu,Quyết định,Quy chế mẫu (ví dụ),vd-001
907/2021/QĐ-UBND,2021-02-01,ended,2026-12-01,2021-02-15,2025-03-20,915/2025/QĐ-UBND,UBND tỉnh Mẫu,Quyết định,Quy chế mẫu cũ (ví dụ),vd-002
```

Ba quy tắc:

1. **Xuất toàn bộ bảng mỗi lần**, không chỉ phần thay đổi. Mỗi lần chạy thay hẳn lần trước: văn bản vắng mặt trong file
   thì lớp hiệu lực chỉ còn theo ViLeOn và vbpl.vn.
2. **Luôn có `issue_date`, và `issuer` cho văn bản địa phương.** Một số hiệu như `25/2024/QĐ-UBND` có ở hàng chục
   tỉnh. Văn bản địa phương chỉ ghép với văn bản của **cùng** cơ quan ban hành: cách viết khác nhau vẫn khớp
   (`UBND An Giang`, `UBND tỉnh An Giang`, `Ủy ban nhân dân tỉnh An Giang`), nhưng không bao giờ ghép sang tỉnh khác.
   Thiếu `issuer` thì chỉ ghép được khi ngày ban hành trùng đúng một văn bản; còn lại thành văn bản riêng.
3. **`as_of` là ngày thu thập**, không phải ngày xuất file.

File có dòng sai (tình trạng lạ, ngày sai, thiếu `as_of`) thì lệnh dừng, chỉ ra số dòng, và không tạo gói nào. Dòng
thiếu số hiệu bị bỏ qua và được đếm.

## 4. Lần chạy đầu

```bash
vn-legal-validity pack overlay vileon-2.0.0+vbpl-8977887 --metadata trang-thai.csv --activate
```

Kết quả mẫu (một file 300 dòng):

```
pack      vileon-2.0.0+vbpl-8977887+meta-77611ae
base      vileon-2.0.0+vbpl-8977887
your data 300 rows used, 296 matched to the pack's documents, 4 new documents, 0 replacements
change    vs vileon-2.0.0+vbpl-8977887 on 2026-12-10: 146 documents change state (unknown→in_force 146); conflicts +0; documents +4 -0
gate      passed (first activation: integrity checked; the change above is shown, not limited)
current   -> vileon-2.0.0+vbpl-8977887+meta-77611ae
```

- `matched`: dòng ghép được với văn bản trong gói nền. `new documents`: văn bản gói nền chưa có, từ nay tra được.
- Lần đầu, lệnh kiểm tra tính toàn vẹn (checksum, nạp được, các câu trả lời đã biết vẫn đúng) và cho xem thay đổi, nhưng
  không giới hạn mức thay đổi: toàn bộ dữ liệu của bạn mới bắt đầu có hiệu lực.

Kiểm tra (không có `--pack` thì các lệnh dùng gói mà `current` trỏ tới):

```bash
vn-legal-validity pack info current
vn-legal-validity state "Quyết định 915/2025/QĐ-UBND" --on 2026-12-10
vn-legal-validity selftest
```

## 5. Chạy dịch vụ

```bash
vn-legal-validity serve --pack current --watch          # REST, cổng 8080
vn-legal-validity mcp --http --pack current --watch     # MCP qua HTTP
```

Với `--watch`, mỗi 60 giây (đổi bằng `--check-every`) dịch vụ xem `current` có trỏ sang gói khác không. Có thì nó nạp
gói mới, kiểm checksum, rồi đổi trong lúc vẫn phục vụ (đo trên macOS với gói 169 nghìn văn bản: nạp lại khoảng
1 giây). Gói mới lỗi thì dịch vụ giữ gói cũ và ghi cảnh báo vào log.

Docker: chưa có ảnh công khai, nên build ảnh từ mã nguồn (trong thư mục repository), một lần cho mỗi phiên bản:

```bash
docker build -f deploy/Dockerfile -t vn-legal-validity:<phiên bản> .
```

Chạy dịch vụ (thư mục gói trên máy chủ: `/srv/packs`, gắn chỉ đọc). Ảnh đặt sẵn `VN_LEGAL_VALIDITY_PACK=/packs/current`
và chạy được với bất kỳ UID nào:

```bash
docker run -d -p 8080:8080 -v /srv/packs:/packs:ro -e VN_LEGAL_VALIDITY_API_TOKENS="$TOKEN" \
    vn-legal-validity:<phiên bản> vn-legal-validity serve --host 0.0.0.0 --port 8080 --watch
```

Link `current` là tương đối (chỉ chứa tên gói), nên đúng cả trên máy chủ lẫn trong container.

## 6. Chạy hằng ngày

Script mẫu [examples/refresh_daily.sh](../examples/refresh_daily.sh):

```bash
BASE_PACK=vileon-2.0.0+vbpl-8977887 EXPORT=/srv/exports/trang-thai.csv VN_LEGAL_VALIDITY_PACKS=/srv/packs \
    ./refresh_daily.sh
```

crontab (2 giờ sáng, sau bước xuất file của bạn):

```
0 2 * * * /opt/xuat-trang-thai.sh && BASE_PACK=vileon-2.0.0+vbpl-8977887 EXPORT=/srv/exports/trang-thai.csv VN_LEGAL_VALIDITY_PACKS=/srv/packs /opt/refresh_daily.sh >> /var/log/validity-refresh.log 2>&1
```

Máy chủ không có Python: chạy cùng lệnh trong container (ảnh ở mục 5). Container ghi vào thư mục gói, nên chạy nó
với UID của chủ thư mục; giới hạn 1 GiB là đủ:

```bash
docker run --rm --user "$(id -u):$(id -g)" --memory=1g \
    -v /srv/packs:/packs -v /srv/exports:/exports:ro -e VN_LEGAL_VALIDITY_PACKS=/packs \
    vn-legal-validity:<phiên bản> vn-legal-validity pack overlay vileon-2.0.0+vbpl-8977887 \
    --metadata /exports/trang-thai.csv --activate --keep 7
```

Mã thoát của `docker run` là mã thoát của lệnh bên trong (bảng dưới).

Mã thoát, để đặt cảnh báo:

| Mã | Nghĩa | Việc cần làm |
|---|---|---|
| 0 | xong (cùng file, cùng ngày: không làm gì thêm) | không |
| 1 | thất bại: file xuất hỏng, thiếu gói nền… | đọc dòng lỗi, sửa, chạy lại |
| 2 | gọi lệnh sai | sửa lệnh |
| 4 | đã build nhưng **không** kích hoạt: thay đổi bất thường | một người xem (mục 7) |

Chạy lại cùng một file với cùng ngày `as_of` không tạo gói mới. Sau khi nâng phiên bản, lần chạy đầu build lại gói
(phiên bản mới có thể ghép dữ liệu khác đi).

## 7. Khi lệnh trả về 4

Gói mới đã nằm trong thư mục gói nhưng `current` vẫn trỏ gói cũ; dịch vụ không đổi gì. Lệnh in kiểm tra nào không đạt:

```
gate      NOT ACTIVATED: the change does not look like a routine refresh; a person decides
  FAIL  your data's documents: 299 of the 300 documents your data covers (99.7%; at most 10%)
current   unchanged: vileon-2.0.0+vbpl-8977887+meta-deea4f9
review    vn-legal-validity pack diff vileon-2.0.0+vbpl-8977887+meta-deea4f9 vileon-2.0.0+vbpl-8977887+meta-9b8f28b
then      vn-legal-validity pack activate vileon-2.0.0+vbpl-8977887+meta-9b8f28b    (if the change is right)
```

Ngưỡng của một lần cập nhật bình thường (đổi được bằng tuỳ chọn):

| Kiểm tra | Mặc định | Tuỳ chọn |
|---|---|---|
| văn bản đổi tình trạng, trên toàn gói | ≤ 0,5% | `--max-flip-share` |
| văn bản trong dữ liệu của bạn đổi tình trạng | ≤ 10% | `--max-metadata-flip-share` |
| conflict mới | ≤ 20 | `--max-new-conflicts` |
| văn bản biến mất | 0 | `--max-removed-share` |

Xử lý:

1. Xem `pack diff` (lệnh in sẵn câu lệnh).
2. Thay đổi đúng (ví dụ thu thập bù sau nhiều tuần, hoặc thêm một nguồn mới): `vn-legal-validity pack activate <gói mới>`.
3. Thay đổi sai (lệch cột, thiếu dòng, mọi văn bản thành `ended`): sửa bước xuất rồi chạy lại. Gói hỏng sẽ bị xoá
   ở lần `--keep` sau.

## 8. Quay lui

`pack overlay --activate` và `pack activate` đều in sẵn lệnh quay lui:

```bash
vn-legal-validity pack activate <gói trước>
```

Dịch vụ chạy với `--watch` tự chuyển về trong vòng một chu kỳ kiểm tra. `--keep N` giữ N gói mới nhất của cùng gói
nền, và luôn giữ gói đang dùng, gói trước đó và gói nền.

## 9. Chỉ mục tìm kiếm của bạn (cuVS, Milvus, Elasticsearch…)

- **Đơn giản nhất:** gắn hiệu lực lúc truy vấn (`annotate`, middleware LangChain / Deep Agents, REST `/v1/annotate`,
  công cụ MCP `annotate_results`). Chỉ mục không lưu gì về hiệu lực, nên không có gì phải làm mới; re-index cũng
  không ảnh hưởng.
- **Nếu lưu trường hiệu lực vào Milvus** (`vv_*`): sau mỗi lần kích hoạt, chạy
  `vn-legal-validity pack diff <gói trước> current --changed-ids changed.csv`, rồi enrich và upsert đúng các dòng đó
  ([updates.md](updates.md) mục 6).

## 10. Dữ liệu của bạn ở đâu

- Gói có dữ liệu của bạn chỉ nằm trên máy bạn. `pack publish` từ chối loại gói này.
- Khi chạy, không lệnh nào gọi mạng; chỉ `pack pull`, `pack publish` và `pack upstream` làm vậy khi bạn gọi chúng.
- Gói được build ngay trên máy bạn; file xuất không đi đâu cả.

## 11. Kubernetes (Helm, tuỳ chọn)

```yaml
pack:
  name: current
  watch: true
  existingClaim: vn-legal-validity-pack    # chứa gói nền; ReadWriteMany nếu nhiều replica trên nhiều node
refresh:
  enabled: true
  schedule: "0 2 * * *"
  timeZone: Asia/Ho_Chi_Minh
  base: vileon-2.0.0+vbpl-8977887
  metadataClaim: trang-thai-export     # PVC chứa file xuất
  metadataFile: trang-thai.csv
```

CronJob ghi vào volume gói (pod của job cần quyền ghi: `fsGroup` trong `podSecurityContext`, hoặc SCC restricted của
OpenShift); các pod dịch vụ chỉ đọc và tự theo `current`. Job trả về 4 thì không chạy lại: đặt cảnh báo cho job thất
bại.

## 12. Sự cố thường gặp

| Hiện tượng | Nguyên nhân | Cách xử lý |
|---|---|---|
| `metadata needs the columns number, status` | thiếu cột, hoặc tên cột khác | đặt tên cột theo mục 3 |
| `bad metadata row(s): row 12: status 'valid' …` | tình trạng ngoài danh sách | ánh xạ theo bảng ở mục 3 |
| `row 7: no as_of` | thiếu ngày thu thập | thêm cột `as_of`, hoặc `--metadata-as-of` |
| `no pack at 'vileon-2.0.0+vbpl-8977887'` | chưa có gói nền trong thư mục gói | mục 2; kiểm tra `VN_LEGAL_VALIDITY_PACKS` |
| `… lies over …, which is neither beside it nor among the local packs` | gói nền bị xoá hoặc ở thư mục khác | đặt gói nền cùng thư mục, hoặc truyền gói nền thay cho `current` |
| `… records no base pack` | lấy gói build bằng `pack build --metadata` làm nền | dùng gói build không có `--metadata` |
| `… current is not a link` | có một thư mục tên `current` | đổi tên thư mục đó |
| nhiều dòng thành `new documents` | thiếu `issue_date`, hoặc số hiệu ghi khác | thêm `issue_date` và `issuer` |
| `kept apart: N issuer differs` | gói nền có số hiệu đó nhưng của cơ quan khác (thường là tỉnh khác) | đúng là văn bản khác thì không cần làm gì; nếu là cùng một cơ quan, sửa cách ghi `issuer` (xem ví dụ trong `pack info` của gói mới, mục `crosswalk.issuer_differs_examples`) |
| `kept apart: N issuer missing` | văn bản địa phương thiếu `issuer` (ở dòng của bạn, hoặc ở văn bản trong gói nền) và ngày ban hành không trùng đúng một văn bản | thêm `issuer`, hoặc ghi đúng `issue_date` |
| dịch vụ không đổi gói | thiếu `--watch`, `--pack` không phải `current`, hoặc gói mới lỗi | xem log `pack_watch` và metric `vn_legal_validity_pack_watch_checks_total{result="failed"}` |
| ngày nào cũng ra mã 4 | ngưỡng quá chặt so với nhịp thay đổi của bạn | xem `pack diff`; nới ngưỡng (mục 7) |
| container bị dừng vì thiếu bộ nhớ (mã 137) dù giới hạn ≥ 416 MiB; `doctor` báo `huge pages WARN` | máy Linux để transparent huge pages ở `always` và tiến trình giữ nguyên cài đặt đó (`VN_LEGAL_VALIDITY_THP=system`) | bỏ biến đó (mặc định dịch vụ tự tắt huge pages), hoặc đặt chế độ của máy là `madvise`/`never`, hoặc tăng giới hạn khoảng 100 MiB |

Xem thêm: [metadata-source.md](metadata-source.md) (quy tắc ghép và thứ tự ưu tiên giữa các nguồn),
[updates.md](updates.md) (nhịp cập nhật), [production.md](production.md) (vận hành), và notebook
`notebooks/07_your_own_data.ipynb` (chạy thử từng bước).
