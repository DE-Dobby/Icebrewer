# The pictures of 0.5.0

[Korean](pictures.ko.md)

`make_pictures.py` takes all of them in one go, from a sample project which it
builds itself:

```bash
python docs/media/make_pictures.py --install
```

It needs Chrome or Chromium, `playwright` and `pillow`. Sizes are of the file in
pixels. Everything is taken in a desktop browser at a PC width, a window of
1440 × 900 at twice the scale, the video too; the window is 970 high for
**Tables** and for the crops of the settings 980, or 1100 for the Join. The pictures of the main
README are in English; the Korean README has its own, with Korean screens and
step names. Of the guide's own pictures, the crops named `guide-` are in English;
the jobs list, Flow + YAML, code screen, change history, run history and tables
are in the language of the page.

Look at every picture before committing it: no personal paths, names or
addresses, nothing cut off, and no empty state by accident.

The pictures of the collect, schedule and Airflow pages (`collect-step`, `schedule-job`, `schedule-tab` and `airflow-dag`, each also
with `-ko`) are not made by the script: they are taken by hand in a window of
1280 × 800 at twice the scale, from a project of the files in `examples/collect`.
The schedule is switched on against a made-up crontab, never the real one.

| File | Screen | State to show | Size |
| --- | --- | --- | --- |
| `orders-en.webp`, `orders-ko.webp` (recording, README) | Editor | Daily sales: the whole graph from left to right; settings of `orders`; step **Add region**; **Preview**; **Run** with the run date; the **Snapshot** of `shop.daily_by_region`; **Column lineage** of `amount` | 2880 × 1800 |
| `editor.png`, `editor-ko.png` (website, blog) | Editor | **Add region** selected: graph, step bar, settings on the right, result below | 2880 × 1800 |
| `jobs.png`, `jobs-ko.png` (guide) | **Jobs** | Left bar, each job's **Flow**, finished jobs with run date, a weekly export running, a failed stock check, **Run all** | 2880 wide, to the end of the list |
| `flow.png`, `flow-ko.png` (guide) | Editor, **Flow + YAML** | **Add region** selected: graph, its lines marked in the YAML, settings and result | 2880 × 1800 |
| `guide-join.png` (guide) | Editor, right column | Settings of a Join: key columns and the rows which come out | the right column |
| `guide-filter.png` (guide) | Editor, right column | Filter with one condition and the number of rows which stay | the right column, 1000 high |
| `guide-table-step.png` (guide) | Editor, right column | Table step with **Replace only the run date** | the right column |
| `guide-required.png` (guide) | Editor | A Join just added with **•••** in the step bar, **Finish step** pressed, required fields marked | 2880 × 1800 |
| `guide-file-chooser.png` (guide) | Editor, file chooser | The folder with one CSV file per day | the window of the chooser |
| `guide-run-date.png` (guide) | Run date panel | Yesterday, Asia/Seoul | the panel |
| `guide-run-dialog.png` (guide) | Run dialog | The run date filled in with an earlier day | the dialog |
| `code.png`, `code-ko.png` (python) | Wide code screen | A Python step: input columns, the value the code takes, the code, **Show result** done, printed text | 2880 × 1800 |
| `changes.png`, `changes-ko.png` (changes) | **Change history** | Daily sales with one rule changed: before above, after below, and the changed condition | 2880 × 1800 |
| `runs.png`, `runs-ko.png` (guide) | **Run history** | Seven days with the daily job on each, today chosen, one run which needs a look | 2880 × 1800 |
| `tables.png`, `tables-ko.png` (guide) | **Tables** | `shop.orders`: how it is made, snapshots, care and first rows | 2880 × 1940 |
| `social.png` (repository preview) | Made from `social.html` | The graph and the step bar from the first frame of the English recording; check that the crop still shows them whole | 1280 × 640 |

For the run history the script moves the daily job's earlier runs to one a day
over the last week. It drops the run which the jobs picture stops half way. The
table's snapshot times stay as they were taken.
