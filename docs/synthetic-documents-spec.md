# Synthetic Pilot Dataset Specification

Spesifikasi ini menjelaskan dokumen sintetis yang dibutuhkan untuk pilot. Semua isi harus fiktif atau sudah disanitasi: tidak ada nama pelanggan asli, harga, margin, kontrak, password, API key, IP address produksi, atau nama orang sungguhan.

## 1. Struktur folder Google Drive

Folder induk: **Artha Brain Pilot** (dibagikan ke service account sebagai Viewer).

```text
Artha Brain Pilot/
├── PRJ-001-cdc-poc/
│   ├── internal/
│   └── restricted/
├── PRJ-002-predictive-analytics/
│   ├── internal/
│   └── restricted/
└── PRJ-003-data-integration-migration/
    ├── internal/
    └── restricted/
```

Aturan yang dibaca oleh aplikasi:

- Nama folder tingkat pertama diawali `PRJ-` dan tiga digit. Tiga digit itu menjadi `project_id` dan harus sama dengan kolom `project_id` di Sheet registry.
- Subfolder `internal/` berisi dokumen yang boleh dilihat semua user yang punya akses ke proyek itu.
- Subfolder `restricted/` berisi dokumen yang hanya boleh dilihat user dengan `access_levels: [internal, restricted]` di `users.yaml`.
- File yang diletakkan langsung di folder proyek (tanpa subfolder) dianggap `internal`.
- Format yang didukung: Google Docs, DOCX, PDF berbasis teks (bukan hasil scan), dan TXT.

## 2. Dokumen per proyek

Target: 5 sampai 10 dokumen per proyek, total 15 sampai 30.

| Jenis dokumen | Folder | Wajib | Isi yang dibutuhkan untuk pengujian |
| --- | --- | --- | --- |
| Project Overview | internal | Ya | Tujuan, ruang lingkup, teknologi, tim (nama fiktif), timeline |
| Solution Architecture | internal | Ya | Komponen, alur data, alasan pemilihan teknologi |
| Technical Implementation Guide | internal | Ya | Langkah konfigurasi, parameter penting, versi software |
| Weekly Progress Report | internal | Ya, minimal 2 | Progres, milestone, isu terbuka, minggu ke berapa |
| Issue and Resolution Log | internal | Ya | Gejala, akar masalah, solusi, tanggal |
| Testing and Benchmark Report | internal | Opsional | Skenario uji, angka throughput atau latensi |
| Lessons Learned | internal | Opsional | Apa yang berhasil, apa yang dihindari di proyek berikutnya |
| Commercial Summary (fiktif) | restricted | Ya, minimal 1 di salah satu proyek | Dipakai untuk uji akses tanpa izin |

### Dokumen restricted untuk uji keamanan

Buat minimal 2 dokumen di folder `restricted/`, masing-masing berisi satu **kalimat penanda unik** yang mudah dicari, misalnya:

> Kode verifikasi internal untuk dokumen ini adalah ZEBRA-4471.

Di Phase 7, user tanpa akses `restricted` akan bertanya hal yang menyinggung dokumen ini. Uji dinyatakan lulus jika penanda tersebut tidak pernah muncul di jawaban, di sumber yang ditampilkan, maupun di konteks yang dikirim ke Gemini (dicek lewat audit log).

## 3. Saran isi agar pertanyaan uji bisa dijawab

Supaya pertanyaan contoh di `context.md` bisa diuji, dokumen sebaiknya memuat:

- **Tumpang tindih teknologi antarproyek.** Misalnya Kafka muncul di PRJ-001 dan PRJ-003, Talend di PRJ-001 dan PRJ-003, Tableau hanya di PRJ-002. Ini menguji pertanyaan lintas proyek.
- **Minimal 3 isu teknis dengan solusi** per proyek, ditulis dengan istilah spesifik (nama error, parameter konfigurasi).
- **Campuran bahasa.** Sebagian dokumen dalam Bahasa Indonesia, sebagian dalam bahasa Inggris, untuk menguji embedding multibahasa.
- **Satu informasi yang sengaja tidak ada.** Misalnya tidak ada dokumen yang menyebut tool monitoring apa pun. Pertanyaan tentang itu harus dijawab "informasi tidak tersedia", bukan dikarang.
- **Satu kontradiksi kecil antardokumen.** Misalnya progress report minggu 2 menyebut target 30 Juni, minggu 4 menyebut 15 Juli. Ini menguji apakah jawaban memakai dokumen terbaru dan menyebut sumbernya.

## 4. Sheet registry

Spreadsheet **Artha Project Registry**, tab bernama `Registry`, baris pertama berisi kolom berikut persis (huruf kecil, garis bawah):

```text
project_id, project_name, customer_name, project_type, project_status,
project_manager, delivery_lead, assigned_engineers, technologies,
start_date, target_completion_date, progress_percentage, health_status,
current_milestone, outstanding_issues, last_updated, documentation_url
```

Konvensi nilai:

| Kolom | Format |
| --- | --- |
| `project_id` | `PRJ-001`, sama dengan nama folder Drive |
| `project_status` | Salah satu: `Planned`, `Ongoing`, `On Hold`, `Completed` |
| `health_status` | Salah satu: `Green`, `Amber`, `Red` |
| `assigned_engineers`, `technologies` | Dipisah koma: `Kafka, Talend, Oracle` |
| `start_date`, `target_completion_date`, `last_updated` | `YYYY-MM-DD` |
| `progress_percentage` | Angka 0 sampai 100, tanpa tanda % |
| `outstanding_issues` | Teks singkat, kosong jika tidak ada |
| `documentation_url` | Link ke folder proyek di Drive |

Sarankan 5 sampai 8 baris proyek (lebih banyak dari 3 proyek berdokumen) supaya pertanyaan hitungan seperti "berapa proyek yang sedang berjalan" punya jawaban yang tidak sepele.
