# Skill Radar: dự báo xu hướng nghề nghiệp CNTT

Đề tài: từ tin tuyển dụng và hoạt động cộng đồng lập trình, cho biết kỹ năng và nhóm nghề nào đang lên, đứng yên hay đi xuống, và dự báo một năm tới.

## Kiến trúc: một luồng, mỗi công nghệ một nhiệm vụ

```
 Tải dữ liệu        [1] Bronze          [2] Silver           [3] Gold             [4] Mô hình          [5] Phục vụ        Dashboard
 Python requests ─► HDFS ─────────────► Spark DataFrame ───► Spark SQL ─────────► Spark MLlib ───────► SQLite gold.db ──► Streamlit
                    lưu nguyên dữ liệu  làm sạch, trích      tổng hợp, tạo        GBT dự báo 4 quý     bảng nhỏ đọc nhanh   3 trang
                    thô                 kỹ năng              bảng đặc trưng
```
Mỗi bước đọc đầu ra của bước trước trên HDFS (`hdfs://localhost:9000/skill_radar/...`). Bỏ bất kỳ bước nào thì dashboard không có số liệu.

| Bước | Công nghệ | Đầu vào | Xử lý | Đầu ra |
| --- | --- | --- | --- | --- |
| Tải | Python `requests` (`ingest/`) | API Hacker News, npm, Stack Exchange, GitHub Archive | tải về, có cache, chạy tiếp được khi bị ngắt | `data/raw/*` |
| 1. Bronze | HDFS (Hadoop 3.3.6, Docker) | `data/raw/*` | đưa nguyên file lên HDFS, file đã có thì bỏ qua | `bronze/hn` 186 file, `bronze/gharchive` 137 file 9,33 GB, `bronze/npm`, `bronze/stackexchange` |
| 2. Silver | Spark DataFrame (`flow/silver.py`) | bronze | tách bình luận gốc, bỏ HTML, bỏ tin rỗng, ngắn, trùng, trích 75 kỹ năng và đặc trưng song song trên 4 lõi. Đọc 18,8 triệu sự kiện GitHub, giữ pull request mở mới | `silver/posting` 93.354 tin, `silver/gh_pr` 678.868 pull request, `silver/npm_month`, `silver/se_quarter` |
| 3. Gold | Spark SQL (`flow/gold.py`) | silver | GROUP BY, hàm cửa sổ (AVG OVER, LAG, LEAD, hồi quy độ dốc 8 quý) | `gold/demand_quarter`, `category_quarter`, `skill_year`, `signal_quarter`, `features` |
| 4. Mô hình | Spark MLlib (`flow/model.py`) | `gold/features` | Pipeline StringIndexer → OneHotEncoder → VectorAssembler → GBTRegressor, kiểm chứng theo mốc thời gian | `gold/forecast`, `backtest`, `model_score`, `model_selection`, `importance` |
| 5. Phục vụ | SQLite (`flow/serve.py`) | `gold/*` trên HDFS | chép các bảng nhỏ ra một file | `data/gold.db` |
| Dashboard | Streamlit + Plotly (`app.py`) | `gold.db` | Tổng quan, Dự báo, Hạ tầng dữ liệu | |

Vì sao có bước 5: dashboard cần mở nhanh và chạy được trên Streamlit Cloud, nơi không có Spark hay HDFS.

## Mô hình dự báo
- Mục tiêu: tỷ lệ tin nhắc tới một kỹ năng (hoặc nhóm nghề) sau 4 quý, so với trung bình năm vừa qua. Thay đổi vượt ±1 điểm % là Tăng hoặc Giảm, còn lại là Ổn định.
- Đặc trưng (Spark SQL): độ lệch 3 quý gần nhất, độ dốc 8 quý, mức trung bình năm qua, quy mô thị trường, nhóm nghề, tăng trưởng GitHub, npm, Stack Overflow.
- Không nhìn trước tương lai: tại mỗi mốc, mô hình chỉ học các dòng có kết quả đã biết. Cấu hình (độ sâu cây, có dùng tín hiệu cộng đồng không) chọn bằng dữ liệu đến 2022Q4, sau đó chấm một lần trên các mốc tiếp theo.
- Kết quả đo được (giai đoạn kiểm tra, 53 kỹ năng chiếm từ 1% số tin): Spark MLlib GBT macro-F1 0,452, giữ nguyên quý cuối 0,488, luôn đoán Ổn định 0,264. Mô hình đoán hướng tốt hơn đoán bừa rõ rệt nhưng chưa vượt cách giữ nguyên quý cuối.

## Chạy
```powershell
pip install -r requirements-pipeline.txt                 # cần Java 17
docker compose -f infra/docker-compose.yml up -d         # bật HDFS, giao diện http://localhost:9870
python -m skill_radar.ingest.hn                          # tải dữ liệu (có cache)
python -m skill_radar.ingest.npm
python -m skill_radar.ingest.stackexchange               # đặt SE_API_KEY để chạy đủ trong 1 ngày
python -m skill_radar.ingest.gharchive                   # ~9,3 GB
python -m skill_radar.flow.run                           # 5 bước trên Spark + HDFS
python -m streamlit run skill_radar/app.py --server.port 8502
python -m pytest -q tests
```
Chạy tiếp từ một bước: `python -m skill_radar.flow.run --from gold` (hoặc `model`, `serve`).
Dữ liệu HDFS nằm ở `skill_radar/data/hdfs/` (ổ D, gitignore). Thư mục tạm của Spark ở `skill_radar/data/spark_tmp/`.

## Dashboard (3 trang)
- **Tổng quan**: xu hướng 7 nhóm nghề, kỹ năng tăng và giảm mạnh nhất năm qua, xếp hạng kỹ năng qua các năm, dự báo nổi bật.
- **Dự báo**: dự báo từng kỹ năng và nhóm nghề một năm tới kèm khoảng 80%, độ tin cậy của mô hình (macro-F1, Precision, Recall, ma trận nhầm lẫn).
- **Hạ tầng dữ liệu**: luồng xử lý với số dòng và thời gian từng bước, dung lượng trên HDFS, các bảng dữ liệu đã thu thập kèm 50 dòng mẫu.

## Triển khai online (Streamlit Community Cloud)
Dashboard chỉ cần `skill_radar/data/gold.db` (nằm trong git) và `requirements.txt`. Chọn repo, nhánh `main`, Main file path `skill_radar/app.py`, Python 3.11.

## Giới hạn
- Hacker News thiên về công ty công nghệ ở Mỹ, không đại diện cho mọi thị trường.
- Kỹ năng nhận diện bằng từ khóa. Remote, lương, cấp bậc lấy bằng regex, chưa đối chiếu thủ công.
- GitHub Archive chỉ lấy mẫu 1 giờ mỗi tháng.
- Cụm HDFS có một DataNode, Spark chạy chế độ local 4 lõi trên một máy.
