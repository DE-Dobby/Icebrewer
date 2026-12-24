# Union and join rules

[Korean](combine.ko.md)

Union matches exact column names in first-seen order. Repeating an input
repeats its rows and increases its input count. Use `dedupe` to remove
duplicates. By default all inputs must have the same columns. Union accepts
null-only Arrow types and widens within integers, floating-point types,
strings, binary values, decimals, dates, and timestamp
units. The same holds inside lists, structs and maps, so a file and an Iceberg
table with the same columns combine. Unsigned integers combine with signed
ones in a signed type. A day with only whole numbers or only dates still
combines: union widens integers with floating-point numbers to double,
integers with decimals to a wider decimal, decimals of different scales, and
dates with timestamps which have no time zone. Beside a decimal, a float
stands for its shortest text. A value which does not fit stops the run. Join
keys, upsert keys and `exists_in` do not widen this way. Otherwise
types must match; a timestamp with a time zone does not match one without.
Use SQL to cast explicitly. A list, struct or map cannot be a key.

A join keeps one key, including right-only keys in right and full joins. If
both inputs have `amt`, the left keeps `amt` and the right becomes
`store_ok_amt` when its input ID is `store_ok`. If taken, the name gets
`_2`, then `_3`, and so on. Preview shows each rename.

Growth is measured against left rows for left and inner joins, and against
right rows for right joins. Many orders matching one customer is normal in
a left join. Two customer records for the same order key multiply that order
and trigger a warning, even if another order drops out. Full joins report
both sides separately. Their net change follows the left input and includes
unmatched right rows, which alone do not trigger a multiplication warning.

Use `by: id` when both sides share a key name. For different names or multiple keys, map each left column to its right counterpart, for example `by: {customer_id: cust_id, region: area}`. Every pair must match. A null in any key prevents a match. Each pair contributes one output column under its left name. Right and full joins fill it from the right for unmatched right rows. Each input key can appear only once per side.
