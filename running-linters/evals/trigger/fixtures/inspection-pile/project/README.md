# toollend

Lending records for a neighbourhood tool library: who has what, when it is due,
what is reserved and what people owe. Data lives in one JSON file that the
volunteers keep on the front-desk laptop.

## Using it

    pip install -e .
    toollend items add "Cordless drill" --category power
    toollend members add "Priya Raman" --email priya@example.org
    toollend lend ITM-0001 MEM-0001
    toollend loans
    toollend return LN-0001
    toollend report overdue
    toollend import members signups.csv
    toollend tools labels --file labels.txt

The data file is `toollend.json` in the current directory; pass `--data PATH`
to use another. `--today YYYY-MM-DD` pins the date, which is handy when entering
paper slips after the fact.

## Lending rules

| Category  | Loan period | Daily late fee |
| --------- | ----------- | -------------- |
| hand      | 14 days     | 0.25           |
| power     | 7 days      | 1.00           |
| garden    | 7 days      | 0.50           |
| specialty | 3 days      | 2.00           |

Due dates never fall on a day the library is closed (Sunday and Monday).
Members who owe 10.00 or more cannot borrow until they pay.

## Development

    pip install -e . pytest
    pytest

## Layout

- `src/toollend/domain` plain records
- `src/toollend/policies` the lending rules
- `src/toollend/services` operations the desk performs
- `src/toollend/storage` the JSON data file and its migrations
- `src/toollend/reports` tables and exports
- `src/toollend/notices` reminder messages
- `src/toollend/cli` the command line
- `src/toollend/importers` bringing over the old spreadsheets
- `src/toollend/exports`, `integrations` files for other people and systems
- `src/toollend/maintenance` housekeeping jobs
