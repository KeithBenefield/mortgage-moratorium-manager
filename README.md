# Mortgage Moratorium Manager

A small Windows desktop app for tracking payments on one or more mortgages or personal loans. Each mortgage keeps its own payment history, loan terms, backups and reports, and the app builds a PDF report showing the balance over time.

## Getting started

**Run the exe:** double-click `main.exe`. No Python install is needed.

**Run from source:**

```powershell
git clone <repository-url>
cd <repository-folder>
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

Running from source needs Windows with Python 3 (built with Python 3.13.1) and Tkinter, which comes with the standard Windows Python installer, plus the packages in `requirements.txt` (pandas, openpyxl, matplotlib, seaborn and tkcalendar). No Strawberry Perl or MiKTeX is needed; the PDF report is drawn by matplotlib.

### Where your data is kept

The app keeps its data in a `mortgages\` folder in the folder it is started from. When you double-click `main.exe`, that is the folder the exe is in, so `mortgages\` is created next to the exe. If it is started from another folder, for example from a command prompt or a shortcut with a different "Start in" folder, `mortgages\` is created in that folder instead. Each mortgage has its own folder, for example `mortgages\mortgage_1\`, containing:

- `mortgage_data.xlsx`: the payment history (one Excel file per mortgage, not one sheet per mortgage)
- `loan_terms.json`: the saved loan terms and optional loan details
- `owner_name.txt`: the owner name
- `backups\`: timestamped backups
- `mortgage_report.pdf` and `mortgage_report_full.pdf`: the reports

`mortgages\mortgages.json` lists the mortgages, the archived mortgages, and which one was open last. Keep the whole `mortgages\` folder if you move or back up the app.

On first run, the app creates `mortgages\` with a blank "Mortgage 1". If files from an earlier single-mortgage version (`mortgage_data.xlsx`, `loan_terms.json`, `owner_name.txt`, `mortgage_report.pdf`, `backups\`) are in the same folder and `mortgages\` does not exist yet, they are copied into `mortgages\mortgage_1\`; the originals are left in place.

## Setting up a mortgage

A new mortgage opens blank. The **Starting Balance ($)** and **Interest Rate (%)** fields are empty, and **Term (Years)** shows 10 and **Payment Frequency** shows Bi-weekly until you change them.

1. Enter the starting balance, interest rate, term and frequency.
2. As you type, the scheduled payment and current balance are previewed. Nothing is saved yet.
3. Click **Save**. This stores the loan terms and sets the current balance to the starting balance.

Until you click **Save**, the terms and balance are not stored. If you try to record a payment or create a report first, the app asks you to save the loan terms. If you switch mortgages or close the app with unsaved changes, it asks whether to leave without saving.

Once a payment has been recorded, the starting balance, term and payment frequency can no longer be changed for that mortgage. The interest rate can still be changed at any time; click **Save** after changing it, and the new rate applies to payments recorded after the change. Recorded payments and balances are never rewritten.

**Owner Name** is optional. The report header and title, and the email subject and body, use it as "<Owner Name> Mortgage Report", or "Mortgage Report" if it is blank. It is saved per mortgage when you switch mortgages, create a report, or close the app.

## Recording payments

1. Enter the **Payment Amount**. This is the principal-and-interest amount. Any taxes, insurance, PMI or HOA set for the mortgage are added on top automatically.
2. Pick the payment date with the calendar button (▼) if it is not today.
3. **Balance After Payment** shows what the balance will be. Click **Submit Payment**.

The payment is split into interest and principal. If the payment is more than the scheduled payment, the extra goes to principal and is recorded as extra principal. There is no separate Extra Principal field on the main window.

A timestamped backup is made before each payment is saved and before saved loan terms are changed.

## Several mortgages

- The **Mortgage** drop-down selects which mortgage is open. Switching loads that mortgage's terms, owner name and payment history.
- **New Mortgage** adds a mortgage with a name and opens it blank.
- Each mortgage has its own Excel file and folder, so payments never mix.

## Reports

- The summary report (`mortgage_report.pdf`) has a loan summary, a balance chart (scheduled vs. projected balance) and the last five payments. It is refreshed when a payment is recorded, loan terms are saved, or a mortgage is switched.
- **View Report** opens the saved summary report.
- **Full Report** builds and opens `mortgage_report_full.pdf`: the summary page followed by every payment.
- **Send Report** opens your default email program with the recipient, subject and body filled in; attach the PDF yourself.
- **Send Report with desktop Outlook:** tick **Use desktop Outlook (attach PDF)** beside the Email Address field, then click **Send Report**. A draft opens in desktop Outlook with the PDF attached. The app never sends the email; review the draft and send it yourself. If Outlook cannot create the draft or attach the PDF, the app tells you the PDF was not attached and opens the default email program instead.

## Taxes, insurance and loan details (optional)

**Taxes, Insurance & Loan Details** holds optional details saved per mortgage: purchase price, down payment, yearly property taxes, yearly homeowners insurance, monthly PMI, monthly HOA dues, start date and lender name.

- Taxes, insurance, PMI and HOA are worked out per payment for the chosen frequency and added on top of the principal-and-interest payment you enter. They do not reduce the balance. They appear in the payment breakdown and in the report.
- PMI is not charged if the down payment is 20% or more of the purchase price. With **Drop PMI once the balance reaches 80% of the home value** ticked (the default), PMI stops once the balance is at or below 80% of the home value.
- Start date and lender name appear in the report.
- For a personal loan, leave these at 0.

## Quick Calculator

**Quick Calculator** lets you enter a loan amount, rate, term and payment frequency, plus optional taxes, insurance, PMI, HOA, purchase price, down payment and extra principal, to see the scheduled payment, the total payment and a year-by-year amortization. Nothing in the calculator is saved as a mortgage.

## Backups and restoring

**Restore Backup** lists the backups already in the open mortgage's `backups\` folder, which are named `mortgage_data_<date>_<time>.xlsx`. Pick one and confirm. The current state is backed up first, and no backup is deleted by a restore. If the backup has a matching `.terms.json` file, its loan terms are restored too.

**Bringing in an older backup from somewhere else:**

1. Close the app.
2. Copy the old backup `.xlsx` into the `backups\` folder of the mortgage you want to restore it into, for example `mortgages\mortgage_1\backups\`.
3. If the file name does not start with `mortgage_data_`, rename it so it does.
4. If you have the matching `.terms.json` file, copy it into the same folder with the same base name as the spreadsheet.
5. Open the app, select that mortgage, click **Restore Backup**, and pick the copied file.

Backups from older versions have no `.terms.json`. They restore the payment history and keep the loan terms already saved for that mortgage, so check the terms after restoring. If the older file is a live `mortgage_data.xlsx` rather than a backup, close the app and put a copy in the mortgage's `backups\` folder, renamed to start with `mortgage_data_`.

Older payment files that have only the original columns (Payment, Date, Payment Amount, Principal, Interest, Extra Payments, Balance) work. The newer columns are added the next time a payment is saved, and blank cells in older rows count as $0.

## Archiving and deleting a mortgage

Click the small **Manage…** button at the right end of the Owner Name row to open Manage Mortgages.

- **Archive:** select the mortgage in the **Mortgage** drop-down first, then open **Manage…**, click **Archive This Mortgage**, and confirm. Its whole folder (payment history, loan terms, owner name, backups and reports) moves to `mortgages\archive\` and it leaves the drop-down. If it was the last active mortgage, a new blank mortgage is created.
- **Restore from the archive:** open **Manage…**, select the mortgage in the **Archived mortgages** list, and click **Restore Selected**. It comes back with all its files. If an active mortgage already has the same name, the restored one is named "<name> (restored)".
- **Delete:** there is no Delete button on the main window, and an active mortgage cannot be deleted directly. Archive it first, then open **Manage…**, select it in the archived list, and click the small **Delete permanently...** text at the bottom left. A warning names the mortgage and says its files will be permanently removed; the default answer is No. Deleting cannot be undone.

Mortgages cannot be renamed in the app.

## Known limitations

- There is no moratorium handling: a zero payment is rejected.
- A negative amount such as -50 is recorded as a positive payment.
- A payment larger than the remaining balance is rejected, so the final payoff has to be entered as the exact amount.
- The report's projected-balance line is off by one payment, and its average extra payment includes the starting row.
- Mortgages cannot be renamed from the app.
- Interest is one period of the chosen frequency per recorded payment, whatever the dates.
- Once payments are recorded, the starting balance, term and payment frequency cannot be changed for that mortgage (the interest rate still can).
- Payment rows recorded by older versions stored their "extra" amount against the old fixed 915.85 scheduled payment; those stored values are not recalculated.
- If `mortgage_data.xlsx` is missing one of the original columns (Payment, Date, Payment_Amount, Principal, Interest, Extra_Payments, Balance) or is empty, the app replaces it with a fresh file starting at the saved starting balance ($200,000 by default).

## Building the exe (optional)

`main.spec` builds a windowed `dist\main.exe` with PyInstaller:

```powershell
pip install pyinstaller
pyinstaller main.spec
```

`FullPackage.iss` is the Inno Setup script for an optional installer. Its paths are relative to the script: it takes `dist\main.exe` and `README.md` and writes the installer to `Installer\`. It does not bundle or install Strawberry Perl or MiKTeX.

## License

MIT License. See [LICENSE](LICENSE). You may use, copy, modify, and share this software, including for commercial use, as long as the copyright notice and license text are kept with it.
