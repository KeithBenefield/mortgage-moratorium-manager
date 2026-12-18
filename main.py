import tkinter as tk
from tkinter import messagebox
from tkinter import ttk
import pandas as pd
import os
import subprocess
import platform
from datetime import datetime
import seaborn as sns
import matplotlib.pyplot as plt
import webbrowser
import shutil
import json
from tkcalendar import Calendar


# ---------------- Payment costs and calculator math ----------------
DETAIL_DEFAULTS = {
    'annual_taxes': 0.0,        # property taxes per year
    'annual_insurance': 0.0,    # homeowners insurance per year
    'monthly_pmi': 0.0,         # PMI per month
    'pmi_auto_drop': True,      # drop PMI once the balance reaches 80% of the home value
    'monthly_hoa': 0.0,         # HOA dues per month
    'purchase_price': 0.0,
    'down_payment': 0.0,
    'start_date': '',           # MM/DD/YYYY
    'lender': '',
}


def scheduled_payment_amount(principal, annual_rate, term_years, periods_per_year):
    """Standard amortizing payment: M = P*r*(1+r)^n / ((1+r)^n - 1)"""
    r = annual_rate / periods_per_year
    n = max(1, int(round(term_years * periods_per_year)))
    if r == 0:
        return principal / n
    return principal * r * (1 + r) ** n / ((1 + r) ** n - 1)


def home_value_of(details, loan_amount):
    """Home value used for the 80% PMI test: purchase price, or loan + down payment, or the loan amount"""
    if details.get('purchase_price', 0) > 0:
        return details['purchase_price']
    if details.get('down_payment', 0) > 0:
        return loan_amount + details['down_payment']
    return loan_amount


def pmi_applies(details, loan_amount):
    """PMI is charged only when a PMI amount is entered and, if the purchase price and down
    payment are known, the down payment is under 20% of the price."""
    if details.get('monthly_pmi', 0) <= 0:
        return False
    price = details.get('purchase_price', 0)
    down = details.get('down_payment', 0)
    if price > 0 and down > 0 and down >= 0.2 * price - 0.005:
        return False
    if price > 0 and down <= 0 and loan_amount <= 0.8 * price + 0.005:
        return False
    return True


def pmi_for_balance(details, loan_amount, balance, periods_per_year):
    """PMI due with one payment while the balance is above 80% of the home value"""
    if not pmi_applies(details, loan_amount):
        return 0.0
    if details.get('pmi_auto_drop', True) and balance <= 0.8 * home_value_of(details, loan_amount) + 0.005:
        return 0.0
    return details['monthly_pmi'] * 12 / periods_per_year


def escrow_parts(details, loan_amount, balance, periods_per_year):
    """Taxes, insurance, PMI and HOA due with one payment of the chosen frequency"""
    return {
        'taxes': details.get('annual_taxes', 0) / periods_per_year,
        'insurance': details.get('annual_insurance', 0) / periods_per_year,
        'pmi': pmi_for_balance(details, loan_amount, balance, periods_per_year),
        'hoa': details.get('monthly_hoa', 0) * 12 / periods_per_year,
    }


def amortization_by_year(loan_amount, annual_rate, term_years, periods_per_year, details=None, extra_principal=0.0):
    """Year-by-year amortization. Returns (scheduled P&I per payment, rows, totals).
    Each row: year, payments, principal, interest, extra principal, taxes, insurance, PMI, HOA, ending balance."""
    details = dict(DETAIL_DEFAULTS, **(details or {}))
    p_and_i = scheduled_payment_amount(loan_amount, annual_rate, term_years, periods_per_year)
    r = annual_rate / periods_per_year
    balance = loan_amount
    rows = []
    totals = {k: 0.0 for k in ['principal', 'interest', 'extra', 'taxes', 'insurance', 'pmi', 'hoa', 'paid']}
    year = 1
    in_year = 0
    count = 0
    row = None
    max_payments = int(round(term_years * periods_per_year)) * 3 + periods_per_year
    while balance > 0.005 and count < max_payments:
        if row is None:
            row = {'year': year, 'payments': 0, 'principal': 0.0, 'interest': 0.0, 'extra': 0.0,
                   'taxes': 0.0, 'insurance': 0.0, 'pmi': 0.0, 'hoa': 0.0, 'balance': balance}
        interest = balance * r
        principal = min(p_and_i - interest, balance)
        if principal < 0:
            principal = 0.0
        extra = min(extra_principal, balance - principal)
        parts = escrow_parts(details, loan_amount, balance, periods_per_year)
        balance = balance - principal - extra
        count += 1
        in_year += 1
        row['payments'] += 1
        row['principal'] += principal
        row['interest'] += interest
        row['extra'] += extra
        for k in parts:
            row[k] += parts[k]
        totals['principal'] += principal
        totals['interest'] += interest
        totals['extra'] += extra
        totals['paid'] += principal + interest + extra + sum(parts.values())
        for k in parts:
            totals[k] += parts[k]
        if in_year >= periods_per_year or balance <= 0.005:
            row['balance'] = max(balance, 0.0)
            rows.append(row)
            row = None
            in_year = 0
            year += 1
    totals['payments'] = count
    return p_and_i, rows, totals


class MortgageMoratoriumGUI:
    def __init__(self, root, generate_report_on_start=True):
        self.root = root
        self.root.title("Mortgage Moratorium Manager")
        self.root.geometry("680x830")  # Room for mortgage selection, loan terms and extra principal
        self.root.minsize(680, 830)  # Enforce minimum size
        self.root.resizable(False, False)  # Lock window size
        
        # Create centered frame
        self.main_frame = tk.Frame(self.root)
        self.main_frame.pack(expand=True, fill='both', pady=20)
        
        # Configure grid weights in frame
        self.main_frame.grid_columnconfigure(0, weight=1)
        self.main_frame.grid_columnconfigure(1, weight=1)
        self.main_frame.grid_columnconfigure(2, weight=1)  # Equal weight for compact design
        for i in range(15):  # Adjusted for new layout
            self.main_frame.grid_rowconfigure(i, weight=1)
        
        # Each mortgage is kept in its own folder under mortgages\, with its own
        # payment history, loan terms, owner name, backups and report.
        self.base_dir = os.getcwd()
        self.mortgages_dir = os.path.join(self.base_dir, "mortgages")
        self.index_file = os.path.join(self.mortgages_dir, "mortgages.json")
        self.setup_mortgage_storage()
        self.set_mortgage_paths(self.current_mortgage)
        self.load_loan_terms()
        os.makedirs(self.backup_dir, exist_ok=True)
        self.initialize_excel()
        
        # GUI Elements
        self.create_widgets()
        
        # Load initial data
        self.load_data()
        
        # Force window update
        self.root.update_idletasks()
        self.root.wm_geometry("680x830")  # Reinforce size
        self.root.update()
        
        # Save the owner name when the window is closed
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # Delay initial report generation
        if generate_report_on_start:
            self.root.after(500, lambda: self._generate_report_with_size_check())
        
    def _generate_report_with_size_check(self):
        """Wrapper to handle report generation"""
        self.generate_pdf_report(open_pdf=False)
        
    def calculate_monthly_payment(self, principal, annual_rate, years):
        """Calculate monthly payment using your formula"""
        monthly_rate = annual_rate / 12
        n_payments = years * 12
        payment = principal * ((monthly_rate * (1 + monthly_rate)**n_payments) / ((1 + monthly_rate)**n_payments - 1))
        return payment

    def initialize_excel(self):
        """Initialize Excel file with default structure in the current directory if it doesn't exist"""
        if not os.path.exists(self.excel_file):
            if not getattr(self, "terms_saved", True):
                self.df = pd.DataFrame(columns=['Payment', 'Date', 'Payment_Amount', 'Principal', 'Interest', 'Extra_Payments', 'Balance'])
                return
            data = {
                'Payment': [0],
                'Date': [datetime.now().strftime("%m/%d/%Y %H:%M:%S")],
                'Payment_Amount': [0.0],
                'Principal': [0.0],
                'Interest': [0.0],
                'Extra_Payments': [0.0],
                'Balance': [self.starting_balance]
            }
            try:
                df = pd.DataFrame(data)
                df.to_excel(self.excel_file, index=False)
            except Exception as e:
                messagebox.showerror("Error", f"Failed to create Excel file: {str(e)}")
                self.root.quit()
        else:
            try:
                df = pd.read_excel(self.excel_file)
                required_columns = ['Payment', 'Date', 'Payment_Amount', 'Principal', 'Interest', 'Extra_Payments', 'Balance']
                if not all(col in df.columns for col in required_columns) or df.empty:
                    os.remove(self.excel_file)
                    data = {
                        'Payment': [0],
                        'Date': [datetime.now().strftime("%m/%d/%Y %H:%M:%S")],
                        'Payment_Amount': [0.0],
                        'Principal': [0.0],
                        'Interest': [0.0],
                        'Extra_Payments': [0.0],
                        'Balance': [self.starting_balance]
                    }
                    df = pd.DataFrame(data)
                    df.to_excel(self.excel_file, index=False)
            except Exception as e:
                messagebox.showerror("Error", f"Failed to validate Excel file: {str(e)}. Resetting to default.")
                os.remove(self.excel_file)
                data = {
                    'Payment': [0],
                    'Date': [datetime.now().strftime("%m/%d/%Y %H:%M:%S")],
                    'Payment_Amount': [0.0],
                    'Principal': [0.0],
                    'Interest': [0.0],
                    'Extra_Payments': [0.0],
                    'Balance': [self.starting_balance]
                }
                df = pd.DataFrame(data)
                df.to_excel(self.excel_file, index=False)
                
    def load_data(self):
        """Load data from Excel and update GUI"""
        try:
            self.df = pd.read_excel(self.excel_file)
            if not self.df.empty:
                current_balance = self.df['Balance'].iloc[-1]
                # Ensure all columns exist
                for col in ['Payment', 'Principal', 'Interest', 'Extra_Payments']:
                    if col not in self.df.columns:
                        self.df[col] = 0.0 if col != 'Payment' else 0
                        if col == 'Payment' and len(self.df[self.df['Payment_Amount'] > 0]) > 0:
                            self.df.loc[self.df['Payment_Amount'] > 0, 'Payment'] = range(1, len(self.df[self.df['Payment_Amount'] > 0]) + 1)
                        self.df.to_excel(self.excel_file, index=False)
            else:
                current_balance = self.starting_balance
        except FileNotFoundError:
            current_balance = self.starting_balance
            self.initialize_excel()
            if not os.path.exists(self.excel_file):
                self.df = pd.DataFrame(columns=['Payment', 'Date', 'Payment_Amount', 'Principal', 'Interest', 'Extra_Payments', 'Balance'])
        except Exception as e:
            messagebox.showerror("Error", f"Failed to load Excel file: {str(e)}")
            self.root.quit()
            return
            
        self.current_balance_var.set(f"${current_balance:,.2f}")
        self.balance_after_var.set(f"${current_balance:,.2f}")
        self.date_var.set(datetime.now().strftime("%m/%d/%Y"))
        if not getattr(self, "terms_saved", True) and not self.payments_recorded():
            self.current_balance_var.set("")
            self.balance_after_var.set("")
        
    def create_widgets(self):
        """Create GUI widgets with 3-column layout"""
        tk.Label(self.main_frame, text="Mortgage Moratorium Manager", font=("Arial", 14, "bold")).grid(row=0, column=0, columnspan=3, pady=10)
        
        tk.Label(self.main_frame, text="Mortgage:").grid(row=1, column=0, padx=10, pady=6, sticky="w")
        self.mortgage_var = tk.StringVar()
        self.mortgage_combo = ttk.Combobox(self.main_frame, textvariable=self.mortgage_var, state="readonly", width=24)
        self.mortgage_combo.grid(row=1, column=1, padx=10, pady=6, sticky="w")
        self.mortgage_combo.bind("<<ComboboxSelected>>", self.on_mortgage_selected)
        tk.Button(self.main_frame, text="New Mortgage", command=self.new_mortgage_dialog).grid(row=1, column=2, padx=10, pady=6, sticky="w")
        self.refresh_mortgage_list()
        
        tk.Label(self.main_frame, text="Payment Amount ($):").grid(row=2, column=0, padx=10, pady=6, sticky="w")
        self.payment_entry = tk.Entry(self.main_frame)
        self.payment_entry.grid(row=2, column=1, padx=10, pady=6, sticky="w")
        self.payment_entry.bind("<KeyRelease>", self.update_balance_after)
        
        # Compact date display with dropdown button
        self.date_var = tk.StringVar()
        tk.Label(self.main_frame, textvariable=self.date_var).grid(row=2, column=2, padx=10, pady=6, sticky="w")
        tk.Button(self.main_frame, text="▼", command=self.open_calendar_dialog).grid(row=2, column=2, padx=(0, 10), pady=6, sticky="e")
        
        tk.Label(self.main_frame, text="Current Balance:").grid(row=3, column=0, padx=10, pady=6, sticky="w")
        self.current_balance_var = tk.StringVar()
        tk.Label(self.main_frame, textvariable=self.current_balance_var).grid(row=3, column=1, padx=10, pady=6, sticky="w")
        
        tk.Label(self.main_frame, text="Balance After Payment:").grid(row=4, column=0, padx=10, pady=6, sticky="w")
        self.balance_after_var = tk.StringVar()
        tk.Label(self.main_frame, textvariable=self.balance_after_var).grid(row=4, column=1, padx=10, pady=6, sticky="w")
        
        tk.Label(self.main_frame, text="Starting Balance ($):").grid(row=5, column=0, padx=10, pady=6, sticky="w")
        self.starting_balance_entry = tk.Entry(self.main_frame)
        self.starting_balance_entry.grid(row=5, column=1, padx=10, pady=6, sticky="w")
        self.starting_balance_entry.bind("<KeyRelease>", self.preview_loan_terms)
        
        tk.Label(self.main_frame, text="Interest Rate (%):").grid(row=6, column=0, padx=10, pady=6, sticky="w")
        self.interest_rate_entry = tk.Entry(self.main_frame)
        self.interest_rate_entry.grid(row=6, column=1, padx=10, pady=6, sticky="w")
        self.interest_rate_entry.bind("<KeyRelease>", self.preview_loan_terms)
        
        tk.Label(self.main_frame, text="Term (Years):").grid(row=7, column=0, padx=10, pady=6, sticky="w")
        self.term_entry = tk.Entry(self.main_frame)
        self.term_entry.grid(row=7, column=1, padx=10, pady=6, sticky="w")
        self.term_entry.bind("<KeyRelease>", self.preview_loan_terms)
        
        tk.Label(self.main_frame, text="Payment Frequency:").grid(row=8, column=0, padx=10, pady=6, sticky="w")
        self.frequency_var = tk.StringVar()
        self.frequency_combo = ttk.Combobox(self.main_frame, textvariable=self.frequency_var, state="readonly", width=17,
                                           values=[self.FREQUENCY_LABELS[f] for f in self.FREQUENCIES])
        self.frequency_combo.grid(row=8, column=1, padx=10, pady=6, sticky="w")
        self.frequency_combo.bind("<<ComboboxSelected>>", self.preview_loan_terms)
        tk.Button(self.main_frame, text="Save", command=self.apply_loan_terms).grid(row=8, column=2, padx=10, pady=6, sticky="w")
        
        self.scheduled_payment_var = tk.StringVar()
        self.scheduled_label_var = tk.StringVar()
        tk.Label(self.main_frame, textvariable=self.scheduled_label_var).grid(row=9, column=0, padx=10, pady=6, sticky="w")
        tk.Label(self.main_frame, textvariable=self.scheduled_payment_var).grid(row=9, column=1, padx=10, pady=6, sticky="w")
        self.show_loan_terms()
        
        tk.Label(self.main_frame, text="Owner Name:").grid(row=10, column=0, padx=10, pady=6, sticky="w")
        self.owner_entry = tk.Entry(self.main_frame)
        self.owner_entry.grid(row=10, column=1, padx=10, pady=6, sticky="w")
        self.owner_entry.insert(0, self.load_owner_name())
        self.owner_entry.bind("<FocusOut>", lambda event: self.save_owner_name())
        self.owner_entry.bind("<Return>", lambda event: self.save_owner_name())
        # Small, secondary control; archiving and deleting are done in the Manage window.
        tk.Button(self.main_frame, text="Manage…", command=self.open_manage_dialog, font=("Arial", 8),
                  fg="#444444").grid(row=10, column=2, padx=10, pady=6, sticky="e")
        
        tk.Label(self.main_frame, text="Email Address:").grid(row=11, column=0, padx=10, pady=6, sticky="w")
        self.email_entry = tk.Entry(self.main_frame)
        self.email_entry.grid(row=11, column=1, padx=10, pady=6, sticky="w")
        # Optional: open the report as a desktop Outlook draft with the PDF attached
        self.outlook_var = tk.BooleanVar(value=False)
        tk.Checkbutton(self.main_frame, text="Use desktop Outlook\n(attach PDF)", variable=self.outlook_var,
                       justify="left").grid(row=11, column=2, padx=10, pady=2, sticky="w")
        
        button_frame = tk.Frame(self.main_frame)
        button_frame.grid(row=12, column=0, columnspan=3, pady=10)
        tk.Button(button_frame, text="Submit Payment", command=self.submit_payment).pack(side="left", padx=10)
        tk.Button(button_frame, text="View Report", command=self.view_report).pack(side="left", padx=10)
        tk.Button(button_frame, text="Send Report", command=self.send_email_report).pack(side="left", padx=10)
        tk.Button(button_frame, text="Restore Backup", command=self.restore_backup).pack(side="left", padx=10)

        # Extra principal is the amount paid above the scheduled payment. It is not a separate field.

        # Payment breakdown: principal & interest plus optional taxes, insurance, PMI and HOA
        self.breakdown_var = tk.StringVar()
        tk.Label(self.main_frame, textvariable=self.breakdown_var, justify="left", font=("Arial", 8)).grid(
            row=14, column=0, columnspan=3, padx=10, pady=2)

        tools_frame = tk.Frame(self.main_frame)
        tools_frame.grid(row=15, column=0, columnspan=3, pady=6)
        tk.Button(tools_frame, text="Taxes, Insurance & Loan Details", command=self.open_details_dialog).pack(side="left", padx=10)
        tk.Button(tools_frame, text="Quick Calculator", command=self.open_calculator).pack(side="left", padx=10)
        tk.Button(tools_frame, text="Full Report", command=self.full_report).pack(side="left", padx=10)
        self.show_payment_breakdown()

    # ---------------- Multiple mortgages ----------------
    FREQUENCIES = {'biweekly': 26, 'monthly': 12}
    FREQUENCY_LABELS = {'biweekly': 'Bi-weekly', 'monthly': 'Monthly'}

    def archives_exist_on_disk(self):
        root = os.path.join(self.mortgages_dir, 'archive')
        return os.path.isdir(root) and any(os.path.isdir(os.path.join(root, n)) for n in os.listdir(root))

    def setup_mortgage_storage(self):
        """Create mortgages\\ on first run and copy the existing single-mortgage files into 'Mortgage 1'.
        The original files in the app folder are left in place."""
        os.makedirs(self.mortgages_dir, exist_ok=True)
        index = None
        index_exists = os.path.exists(self.index_file)
        if index_exists:
            try:
                with open(self.index_file, 'r', encoding='utf-8') as f:
                    index = json.load(f)
                if not isinstance(index, dict) or not isinstance(index.get('mortgages'), list):
                    index = None
                elif not index['mortgages'] and not index.get('archived') and not self.archives_exist_on_disk():
                    index = None
            except (OSError, ValueError, AttributeError):
                index = None
        if index is None and not index_exists and self.archives_exist_on_disk():
            index = {'current': None, 'mortgages': [], 'archived': []}
        if index is None:
            first = {'id': 'mortgage_1', 'name': 'Mortgage 1'}
            folder = os.path.join(self.mortgages_dir, first['id'])
            os.makedirs(os.path.join(folder, 'backups'), exist_ok=True)
            for name in ['mortgage_data.xlsx', 'loan_terms.json', 'owner_name.txt', 'mortgage_report.pdf']:
                src = os.path.join(self.base_dir, name)
                dst = os.path.join(folder, name)
                if os.path.exists(src) and not os.path.exists(dst):
                    shutil.copy2(src, dst)
            old_backups = os.path.join(self.base_dir, 'backups')
            if os.path.isdir(old_backups):
                for name in os.listdir(old_backups):
                    src = os.path.join(old_backups, name)
                    if os.path.isfile(src) and name.startswith('mortgage_data_'):
                        shutil.copy2(src, os.path.join(folder, 'backups', name))
            index = {'current': first['id'], 'mortgages': [first]}
            self.write_index(index)
        self.mortgage_index = index
        self.archived_list()
        if not index['mortgages']:
            # Every mortgage is archived: start with a new blank mortgage instead.
            self.create_blank_mortgage()
        ids = [m['id'] for m in index['mortgages']]
        self.current_mortgage = index.get('current') if index.get('current') in ids else ids[0]

    def write_index(self, index=None):
        index = self.mortgage_index if index is None else index
        try:
            with open(self.index_file, 'w', encoding='utf-8') as f:
                json.dump(index, f, indent=2)
        except OSError as e:
            messagebox.showerror("Error", f"Failed to save the mortgage list: {str(e)}")

    def mortgage_folder(self, mortgage_id):
        return os.path.join(self.mortgages_dir, mortgage_id)

    def mortgage_name(self, mortgage_id):
        for m in self.mortgage_index['mortgages']:
            if m['id'] == mortgage_id:
                return m['name']
        return mortgage_id

    def set_mortgage_paths(self, mortgage_id):
        """Point all data paths at one mortgage's folder"""
        folder = self.mortgage_folder(mortgage_id)
        os.makedirs(os.path.join(folder, 'backups'), exist_ok=True)
        self.current_mortgage = mortgage_id
        self.excel_file = os.path.join(folder, 'mortgage_data.xlsx')
        self.backup_dir = os.path.join(folder, 'backups')
        self.owner_file = os.path.join(folder, 'owner_name.txt')
        self.terms_file = os.path.join(folder, 'loan_terms.json')
        self.report_file = os.path.join(folder, 'mortgage_report.pdf')

    def refresh_mortgage_list(self):
        names = [m['name'] for m in self.mortgage_index['mortgages']]
        self.mortgage_combo['values'] = names
        self.mortgage_var.set(self.mortgage_name(self.current_mortgage))

    def switch_mortgage(self, mortgage_id):
        """Save the current mortgage's owner name, then load another mortgage's data"""
        if mortgage_id == self.current_mortgage:
            return
        # Unsaved loan terms are not stored just because another mortgage was selected
        if not self.confirm_leave_unsaved():
            self.refresh_mortgage_list()
            return
        self.save_owner_name()
        self.set_mortgage_paths(mortgage_id)
        self.mortgage_index['current'] = mortgage_id
        self.write_index()
        self.load_loan_terms()
        self.initialize_excel()
        self.load_data()
        self.show_loan_terms()
        self.owner_entry.delete(0, tk.END)
        self.owner_entry.insert(0, self.load_owner_name())
        self.payment_entry.delete(0, tk.END)
        if hasattr(self, "extra_entry"):
            if hasattr(self, "extra_entry"):
                self.extra_entry.delete(0, tk.END)
        self.refresh_mortgage_list()
        self.generate_pdf_report(open_pdf=False)

    def on_mortgage_selected(self, event=None):
        name = self.mortgage_var.get()
        for m in self.mortgage_index['mortgages']:
            if m['name'] == name:
                self.switch_mortgage(m['id'])
                return
        self.refresh_mortgage_list()

    def create_mortgage(self, name):
        """Create a new mortgage with default terms and switch to it. Returns its id or None."""
        name = (name or '').strip()
        if not name:
            messagebox.showerror("Error", "Please enter a name for the new mortgage.")
            return None
        if any(m['name'].lower() == name.lower() for m in self.mortgage_index['mortgages']):
            messagebox.showerror("Error", f"A mortgage named '{name}' already exists.")
            return None
        new_id = self.next_mortgage_id()
        os.makedirs(os.path.join(self.mortgage_folder(new_id), 'backups'), exist_ok=True)
        self.mortgage_index['mortgages'].append({'id': new_id, 'name': name})
        self.write_index()
        self.switch_mortgage(new_id)
        self.refresh_mortgage_list()
        return new_id

    def new_mortgage_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("New Mortgage")
        dialog.geometry("320x140")
        dialog.transient(self.root)
        dialog.grab_set()
        tk.Label(dialog, text="Name for the new mortgage:").pack(pady=10)
        name_entry = tk.Entry(dialog, width=30)
        name_entry.pack(pady=5)
        name_entry.focus_set()

        def create(event=None):
            if self.create_mortgage(name_entry.get()):
                dialog.destroy()

        tk.Button(dialog, text="Create", command=create).pack(side="left", padx=40, pady=10)
        tk.Button(dialog, text="Cancel", command=dialog.destroy).pack(side="right", padx=40, pady=10)
        name_entry.bind("<Return>", create)

    # ---------------- Loan terms ----------------
    def periods_per_year(self, frequency=None):
        return self.FREQUENCIES[self.frequency if frequency is None else frequency]

    def total_periods_for(self, term_years=None, frequency=None):
        term_years = self.term_years if term_years is None else term_years
        return max(1, int(round(term_years * self.periods_per_year(frequency))))

    def load_loan_terms(self):
        """Load this mortgage's terms from its loan_terms.json, or use the defaults"""
        terms = self.read_terms_file(self.terms_file)
        self.starting_balance = terms['starting_balance']
        self.annual_rate = terms['annual_rate']
        self.term_years = terms['term_years']
        self.frequency = terms['frequency']
        self.details = {k: terms[k] for k in DETAIL_DEFAULTS}
        self.total_periods = self.total_periods_for()
        self.terms_saved = os.path.exists(self.terms_file)

    def read_terms_file(self, path):
        """Read a terms file; missing or invalid values fall back to defaults"""
        terms = {'starting_balance': 200000.0, 'annual_rate': 0.036, 'term_years': 10.0, 'frequency': 'biweekly'}
        try:
            with open(path, 'r', encoding='utf-8') as f:
                saved = json.load(f)
            balance = float(saved.get('starting_balance', 200000.0))
            rate = float(saved.get('annual_rate', 0.036))
            years = float(saved.get('term_years', 10.0))
            freq = saved.get('frequency', 'biweekly')
            if balance > 0:
                terms['starting_balance'] = balance
            if rate >= 0:
                terms['annual_rate'] = rate
            if years > 0:
                terms['term_years'] = years
            if freq in self.FREQUENCIES:
                terms['frequency'] = freq
            for key in ['annual_taxes', 'annual_insurance', 'monthly_pmi', 'monthly_hoa', 'purchase_price', 'down_payment']:
                value = float(saved.get(key, 0) or 0)
                if value >= 0 and value != float('inf'):
                    terms[key] = value
            terms['pmi_auto_drop'] = bool(saved.get('pmi_auto_drop', True))
            terms['start_date'] = str(saved.get('start_date', '') or '').strip()
            terms['lender'] = str(saved.get('lender', '') or '').strip()
        except (FileNotFoundError, OSError, ValueError, TypeError, AttributeError):
            pass
        for key, value in DETAIL_DEFAULTS.items():
            terms.setdefault(key, value)
        return terms

    def current_terms(self):
        terms = {'starting_balance': self.starting_balance, 'annual_rate': self.annual_rate,
                 'term_years': self.term_years, 'frequency': self.frequency}
        terms.update(self.details)
        return terms

    def write_terms_file(self, path, terms):
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(terms, f, indent=2)

    def save_loan_terms(self):
        """Save this mortgage's terms so they are still there after a restart"""
        try:
            self.write_terms_file(self.terms_file, self.current_terms())
            return True
        except OSError as e:
            messagebox.showerror("Error", f"Failed to save loan terms: {str(e)}")
            return False

    def scheduled_payment(self, principal=None, annual_rate=None, term_years=None, frequency=None):
        """Scheduled payment per period: M = P*r*(1+r)^n / ((1+r)^n - 1),
        r = annual rate / periods per year, n = term years * periods per year"""
        principal = self.starting_balance if principal is None else principal
        annual_rate = self.annual_rate if annual_rate is None else annual_rate
        term_years = self.term_years if term_years is None else term_years
        return scheduled_payment_amount(principal, annual_rate, term_years, self.periods_per_year(frequency))

    def scheduled_biweekly_payment(self, principal=None, annual_rate=None):
        """Kept for compatibility: scheduled payment for the current frequency and term"""
        return self.scheduled_payment(principal, annual_rate)

    def frequency_label(self, frequency=None):
        return self.FREQUENCY_LABELS[self.frequency if frequency is None else frequency]

    def format_years(self, years=None):
        years = self.term_years if years is None else years
        return f"{years:g}"

    def format_rate(self, rate=None):
        """Annual rate as a percentage string, e.g. 3.6%"""
        rate = self.annual_rate if rate is None else rate
        return f"{rate * 100:.4f}".rstrip('0').rstrip('.') + "%"

    def payments_recorded(self):
        """True if at least one payment has been recorded"""
        try:
            return (not self.df.empty) and bool((self.df['Payment_Amount'] > 0).any())
        except Exception:
            return False

    def show_loan_terms(self):
        """Put the current terms into the entry fields and show the scheduled payment"""
        if not getattr(self, "terms_saved", True) and not self.payments_recorded():
            self.starting_balance_entry.delete(0, tk.END)
            self.interest_rate_entry.delete(0, tk.END)
            self.term_entry.delete(0, tk.END)
            self.term_entry.insert(0, self.format_years())
            self.frequency_var.set(self.frequency_label())
            self.scheduled_label_var.set(f"Scheduled {self.frequency_label()} Payment:")
            self.scheduled_payment_var.set("")
            self.current_balance_var.set("")
            self.balance_after_var.set("")
            return
        self.starting_balance_entry.delete(0, tk.END)
        self.starting_balance_entry.insert(0, f"{self.starting_balance:.2f}")
        self.interest_rate_entry.delete(0, tk.END)
        self.interest_rate_entry.insert(0, self.format_rate().rstrip('%'))
        self.term_entry.delete(0, tk.END)
        self.term_entry.insert(0, self.format_years())
        self.frequency_var.set(self.frequency_label())
        self.scheduled_label_var.set(f"Scheduled {self.frequency_label()} Payment:")
        self.scheduled_payment_var.set(f"${self.scheduled_payment():,.2f}")
        if hasattr(self, 'breakdown_var'):
            self.show_payment_breakdown()


    def preview_loan_terms(self, event=None):
        """Show the typed starting balance and scheduled payment before Save.
        Nothing is saved here. Only Save stores the loan terms and current balance."""
        recorded = self.payments_recorded()
        balance_text = self.starting_balance_entry.get().strip().replace('$', '').replace(',', '')
        preview_balance = None
        if not recorded:
            try:
                typed = float(balance_text)
            except ValueError:
                typed = None
            if typed is not None and typed > 0 and typed != float('inf'):
                preview_balance = typed
                self.current_balance_var.set(f"${typed:,.2f}")
                payment_text = self.payment_entry.get().strip()
                extra_text = self.extra_entry.get().strip() if hasattr(self, 'extra_entry') else ''
                if not payment_text and not extra_text:
                    self.balance_after_var.set(f"${typed:,.2f}")
            elif balance_text == '':
                if not getattr(self, "terms_saved", True):
                    self.current_balance_var.set("")
                    if not self.payment_entry.get().strip():
                        self.balance_after_var.set("")
                else:
                    saved = float(self.df['Balance'].iloc[-1]) if not self.df.empty else self.starting_balance
                    self.current_balance_var.set(f"${saved:,.2f}")
                    if not self.payment_entry.get().strip():
                        self.balance_after_var.set(f"${saved:,.2f}")

        principal = self.starting_balance if recorded else (preview_balance if preview_balance is not None else self.starting_balance)
        try:
            rate = float(self.interest_rate_entry.get().strip().rstrip('%').strip()) / 100
        except ValueError:
            rate = self.annual_rate
        try:
            years = float(self.term_entry.get().strip())
        except ValueError:
            years = self.term_years
        freq_label = self.frequency_var.get().strip()
        freq = next((k for k, v in self.FREQUENCY_LABELS.items() if v == freq_label), self.frequency)
        if recorded:
            years = self.term_years
            freq = self.frequency
        if rate < 0 or years <= 0 or years > 50:
            return
        try:
            amount = self.scheduled_payment(principal=principal, annual_rate=rate, term_years=years, frequency=freq)
        except Exception:
            return
        self.scheduled_label_var.set(f"Scheduled {self.frequency_label(freq)} Payment:")
        self.scheduled_payment_var.set(f"${amount:,.2f}")

    def apply_loan_terms(self, show_messages=True):
        """Validate and apply the Starting Balance, Interest Rate, Term and Frequency fields"""
        def fail(msg):
            messagebox.showerror("Error", msg)
            if getattr(self, "terms_saved", True):
                self.show_loan_terms()
            return False

        balance_text = self.starting_balance_entry.get().strip().replace('$', '').replace(',', '')
        rate_text = self.interest_rate_entry.get().strip().rstrip('%').strip()
        term_text = self.term_entry.get().strip()
        freq_label = self.frequency_var.get().strip()
        try:
            new_balance = float(balance_text)
        except ValueError:
            return fail("Starting balance must be a number.")
        try:
            new_rate_pct = float(rate_text)
        except ValueError:
            return fail("Interest rate must be a number (percent, e.g. 3.6).")
        try:
            new_term = float(term_text)
        except ValueError:
            return fail("Term must be a number of years (e.g. 10 or 15).")
        new_freq = next((k for k, v in self.FREQUENCY_LABELS.items() if v == freq_label), None)
        if new_freq is None:
            return fail("Payment frequency must be Bi-weekly or Monthly.")
        if not (new_balance > 0) or new_balance == float('inf'):
            return fail("Starting balance must be greater than zero.")
        if not (new_rate_pct >= 0) or new_rate_pct == float('inf'):
            return fail("Interest rate cannot be negative.")
        if not (new_term > 0) or new_term > 50:
            return fail("Term must be greater than 0 and at most 50 years.")
        new_rate = round(new_rate_pct / 100, 10)

        old = self.current_terms()
        recorded = self.payments_recorded()
        notes = []
        if recorded and abs(new_balance - old['starting_balance']) > 0.004:
            notes.append("The starting balance was not changed: payments have already been recorded for this mortgage.")
            new_balance = old['starting_balance']
        if recorded and (abs(new_term - old['term_years']) > 1e-9 or new_freq != old['frequency']):
            notes.append("The term and payment frequency were not changed: payments have already been recorded for this mortgage.")
            new_term = old['term_years']
            new_freq = old['frequency']

        changed = (abs(new_balance - old['starting_balance']) > 0.004 or abs(new_rate - old['annual_rate']) > 1e-12
                   or abs(new_term - old['term_years']) > 1e-9 or new_freq != old['frequency'])
        if not changed and getattr(self, "terms_saved", True):
            self.show_loan_terms()
            if notes and show_messages:
                messagebox.showwarning("Loan Terms", "\n".join(notes) + "\nNo other loan terms were changed.")
            return False

        # Keep the state before the change so it can be restored later
        if os.path.exists(self.excel_file) and getattr(self, "terms_saved", True):
            self.create_backup(terms=old)
        self.starting_balance = new_balance
        self.annual_rate = new_rate
        self.term_years = new_term
        self.frequency = new_freq
        self.total_periods = self.total_periods_for()
        if not self.save_loan_terms():
            self.starting_balance, self.annual_rate = old['starting_balance'], old['annual_rate']
            self.term_years, self.frequency = old['term_years'], old['frequency']
            self.total_periods = self.total_periods_for()
            self.show_loan_terms()
            return False

        self.terms_saved = True
        # No payments yet: the starting row is the starting balance
        if not recorded and (self.df is None or self.df.empty or not os.path.exists(self.excel_file)):
            self.df = pd.DataFrame({
                'Payment': [0],
                'Date': [datetime.now().strftime("%m/%d/%Y %H:%M:%S")],
                'Payment_Amount': [0.0],
                'Principal': [0.0],
                'Interest': [0.0],
                'Extra_Payments': [0.0],
                'Balance': [new_balance],
            })
            try:
                self.df.to_excel(self.excel_file, index=False)
            except Exception as e:
                messagebox.showerror("Error", f"Failed to save Excel file: {str(e)}")
            self.current_balance_var.set(f"${new_balance:,.2f}")
            self.balance_after_var.set(f"${new_balance:,.2f}")
        elif not recorded and not self.df.empty:
            if float(self.df['Balance'].iloc[0]) != new_balance or len(self.df) > 1:
                self.df = self.df.iloc[[0]].copy()
                self.df.loc[self.df.index[0], 'Balance'] = new_balance
                try:
                    self.df.to_excel(self.excel_file, index=False)
                except Exception as e:
                    messagebox.showerror("Error", f"Failed to save Excel file: {str(e)}")
            self.current_balance_var.set(f"${new_balance:,.2f}")
            self.balance_after_var.set(f"${new_balance:,.2f}")

        self.show_loan_terms()
        self.generate_pdf_report(open_pdf=False)
        if show_messages:
            messagebox.showinfo(
                "Loan Terms",
                ("\n".join(notes) + "\n\n" if notes else "") +
                f"Starting balance: ${self.starting_balance:,.2f}\n"
                f"Interest rate: {self.format_rate()}\n"
                f"Term: {self.format_years()} years, {self.frequency_label().lower()} "
                f"({self.total_periods} payments)\n"
                f"Scheduled {self.frequency_label().lower()} payment: ${self.scheduled_payment():,.2f}"
            )
        return True

    def unsaved_loan_terms(self):
        """True if the loan-term fields differ from what is saved, or were never saved."""
        if not hasattr(self, "starting_balance_entry"):
            return False
        balance_text = self.starting_balance_entry.get().strip().replace('$', '').replace(',', '')
        rate_text = self.interest_rate_entry.get().strip().rstrip('%').strip()
        if not getattr(self, "terms_saved", True):
            return bool(balance_text or rate_text)
        try:
            same = (
                balance_text == f"{self.starting_balance:.2f}"
                or abs(float(balance_text) - self.starting_balance) < 0.005
            ) and (
                abs(float(rate_text) / 100 - self.annual_rate) < 1e-12
            ) and (
                abs(float(self.term_entry.get().strip()) - self.term_years) < 1e-9
            ) and self.frequency_var.get().strip() == self.frequency_label()
        except ValueError:
            same = False
        return not same

    def confirm_leave_unsaved(self):
        """Ask before leaving loan terms that have not been saved. Does not save them."""
        if not self.unsaved_loan_terms():
            return True
        return messagebox.askyesno(
            "Unsaved Loan Terms",
            "This mortgage has loan terms that have not been saved.\nLeave without saving?",
        )

    def apply_pending_terms(self):
        """Loan terms are saved only by the Save button. Kept so older calls do not save on their own."""
        return True

    def load_owner_name(self):
        """Read the saved owner name, or return an empty string"""
        try:
            with open(self.owner_file, 'r', encoding='utf-8') as f:
                return f.read().strip()
        except (FileNotFoundError, OSError, UnicodeDecodeError):
            return ""

    def save_owner_name(self):
        """Save the owner name so it is still there the next time the app opens"""
        try:
            with open(self.owner_file, 'w', encoding='utf-8') as f:
                f.write(self.owner_entry.get().strip())
        except OSError as e:
            messagebox.showerror("Error", f"Failed to save owner name: {str(e)}")

    def get_report_title(self):
        """'<Owner Name> Mortgage Report', or 'Mortgage Report' when no name is entered"""
        name = self.owner_entry.get().strip()
        return f"{name} Mortgage Report" if name else "Mortgage Report"

    def on_close(self):
        """Save the owner name and close. Loan terms are kept only if Save was pressed."""
        if not self.confirm_leave_unsaved():
            return
        self.save_owner_name()
        self.root.destroy()

    def open_calendar_dialog(self):
        """Open a dialog with a calendar for date selection"""
        dialog = tk.Toplevel(self.root)
        dialog.title("Select Date")
        dialog.geometry("300x250")
        dialog.transient(self.root)
        dialog.grab_set()

        cal = Calendar(dialog, selectmode="day", year=datetime.now().year, month=datetime.now().month, day=datetime.now().day)
        cal.pack(padx=10, pady=10)

        def set_date():
            selected_date = cal.get_date()  # Already in M/D/YYYY format
            self.date_var.set(selected_date)
            dialog.destroy()

        tk.Button(dialog, text="OK", command=set_date).pack(pady=5)
        tk.Button(dialog, text="Cancel", command=dialog.destroy).pack(pady=5)

    def update_balance_after(self, event=None):
        """Update Balance After Payment based on entered payment amount"""
        try:
            payment = float(self.payment_entry.get() or 0)
            extra = self.parse_extra_principal()
            payment += extra
            if payment <= 0:
                self.balance_after_var.set(self.current_balance_var.get())
                return
                
            current_balance = float(self.df['Balance'].iloc[-1]) if not self.df.empty else self.starting_balance
            interest_rate = self.annual_rate
            
            bi_weekly_rate = interest_rate / self.periods_per_year()
            interest = current_balance * bi_weekly_rate
            new_balance = current_balance + interest - payment
            
            if new_balance < 0:
                self.balance_after_var.set("Invalid: Payment too large")
            else:
                self.balance_after_var.set(f"${new_balance:,.2f}")
                
        except ValueError:
            self.balance_after_var.set(self.current_balance_var.get())
            
    def submit_payment(self):
        """Process payment and update Excel with interest, principal, and extra payments"""
        if not getattr(self, "terms_saved", True) or self.unsaved_loan_terms():
            messagebox.showwarning("Save", "Save the loan terms before recording a payment.")
            return
        try:
            # Clean the input: remove $, commas, and whitespace
            payment_str = ''.join(filter(lambda x: x.isdigit() or x == '.', self.payment_entry.get().strip()))
            if not payment_str:
                raise ValueError("No valid number entered")
            payment = float(payment_str)
            
            if payment <= 0:
                messagebox.showerror("Error", "Payment amount must be positive")
                return
            try:
                extra_principal = self.parse_extra_principal()
            except ValueError:
                messagebox.showerror("Error", "Extra principal must be a positive number, or left blank.")
                return
                
            current_balance = float(self.df['Balance'].iloc[-1]) if not self.df.empty else self.starting_balance
            interest_rate = self.annual_rate
            payment_number = int(self.df['Payment'].max()) + 1 if not self.df.empty else 1
            bi_weekly_payment = self.scheduled_payment()
            
            # Interest for one period of the chosen payment frequency
            bi_weekly_rate = interest_rate / self.periods_per_year()
            interest = current_balance * bi_weekly_rate
            # Payment Amount is principal and interest (as before). Extra principal is added on top.
            # Taxes, insurance, PMI and HOA are added to the recorded total but do not change the balance.
            parts = self.escrow_parts_now(current_balance)
            escrow = sum(parts.values())
            extra_payment = max(0.0, payment - bi_weekly_payment) + extra_principal
            principal_payment = payment - interest + extra_principal
            new_balance = current_balance + interest - payment - extra_principal
            payment = payment + extra_principal + escrow  # total paid, stored as the payment amount
            
            if new_balance < -0.005:
                messagebox.showerror("Error", "Payment exceeds remaining balance")
                return
            if new_balance < 0:
                new_balance = 0.0
                
            # Use selected date from date_var as in working version
            selected_date = self.date_var.get() + " 00:00:00"
            
            new_row = {
                'Payment': [payment_number],
                'Date': [selected_date],
                'Payment_Amount': [payment],
                'Principal': [principal_payment],
                'Interest': [interest],
                'Extra_Payments': [extra_payment],
                'Balance': [new_balance],
                'Taxes': [parts['taxes']],
                'Insurance': [parts['insurance']],
                'PMI': [parts['pmi']],
                'HOA': [parts['hoa']],
                'Extra_Principal': [extra_principal],
            }
            new_df = pd.DataFrame(new_row)
            self.df = pd.concat([self.df, new_df], ignore_index=True)
            try:
                self.create_backup()
                self.df.to_excel(self.excel_file, index=False)
            except Exception as e:
                messagebox.showerror("Error", f"Failed to save Excel file: {str(e)}")
                return
                
            self.current_balance_var.set(f"${new_balance:,.2f}")
            self.balance_after_var.set(f"${new_balance:,.2f}")
            self.payment_entry.delete(0, tk.END)
            if hasattr(self, "extra_entry"):
                self.extra_entry.delete(0, tk.END)
            self.date_var.set(datetime.now().strftime("%m/%d/%Y"))
            
            self.generate_pdf_report(open_pdf=False)
            self.show_payment_breakdown()
            
            summary = (f"Payment recorded: ${principal_payment:,.2f} to principal, ${interest:,.2f} to interest, "
                       f"${extra_payment:,.2f} extra")
            if extra_principal > 0:
                summary += f" (including ${extra_principal:,.2f} extra principal)"
            if escrow > 0:
                summary += (f"\nAlso included: taxes ${parts['taxes']:,.2f}, insurance ${parts['insurance']:,.2f}, "
                            f"PMI ${parts['pmi']:,.2f}, HOA ${parts['hoa']:,.2f}")
            messagebox.showinfo("Success", summary)
            
        except ValueError as e:
            messagebox.showerror("Error", f"Invalid payment amount or date: {str(e)}")
            return
        except Exception as e:
            messagebox.showerror("Error", f"Unexpected error: {str(e)}")
            return
            
    def generate_pdf_report(self, open_pdf=True, full=False):
        """Generate a PDF report with balance chart and payment history"""
        if not getattr(self, "terms_saved", True):
            if open_pdf:
                messagebox.showwarning("Save", "Save the loan terms before creating the report.")
            return
        try:
            current_balance = float(self.df['Balance'].iloc[-1]) if not self.df.empty else self.starting_balance
            initial_balance = float(self.df['Balance'].iloc[0]) if not self.df.empty else self.starting_balance
            total_payments = float(self.df['Payment_Amount'].sum()) if not self.df.empty else 0.0
            total_interest = float(self.df['Interest'].sum()) if not self.df.empty else 0.0
            payment_history = self.df[self.df['Payment_Amount'] > 0]
            
            # Calculate line chart data: scheduled and projected payments
            scheduled_balances = []
            projected_balances = []
            ppy = self.periods_per_year()
            term_years = self.term_years
            years = [term_years * k / 20.0 for k in range(0, 21)]  # 0, 5%, 10%, ..., 100% of the term
            remaining_balances = []
            bi_weekly_payment = self.scheduled_payment(initial_balance, self.annual_rate)
            bi_weekly_rate = self.annual_rate / ppy
            total_periods = self.total_periods_for()  # term years * payments per year
            payments_made = len(payment_history)
            
            # Calculate average extra payment from history
            avg_extra_payment = float(self.df['Extra_Payments'].mean()) if not self.df.empty and 'Extra_Payments' in self.df.columns else 0.0
            
            # Initialize balances
            scheduled_balance = initial_balance
            projected_balance = initial_balance
            projected_periods = total_periods
            sample_periods = [int(round(total_periods * k / 20.0)) for k in range(1, 21)]
            sample_index = 0
            scheduled_balances.append(scheduled_balance)
            projected_balances.append(projected_balance)
            remaining_balances.append(scheduled_balance)
            
            # Process all periods
            for i in range(total_periods):
                # Scheduled payments
                scheduled_balance = scheduled_balance * (1 + bi_weekly_rate) - bi_weekly_payment
                if scheduled_balance < 0:
                    scheduled_balance = 0
                
                # Projected payments
                if i < payments_made:
                    if i == 0 and self.df['Payment_Amount'].iloc[0] == 0:
                        payment = 0.0
                    else:
                        payment = self.df['Payment_Amount'].iloc[i]
                        # Taxes, insurance, PMI and HOA in the recorded total do not reduce the balance
                        for cost_col in ('Taxes', 'Insurance', 'PMI', 'HOA'):
                            if cost_col in self.df.columns:
                                cost = self.df[cost_col].iloc[i]
                                if cost == cost:
                                    payment -= float(cost)
                    projected_balance = projected_balance * (1 + bi_weekly_rate) - payment
                else:
                    projected_balance = projected_balance * (1 + bi_weekly_rate) - (bi_weekly_payment + avg_extra_payment)
                
                if projected_balance <= 0:
                    projected_periods = i + 1
                    projected_balance = 0
                
                # Interpolate or append at sample points
                # Record the balance at each sample point (every 5% of the term)
                periods_done = i + 1
                while sample_index < len(sample_periods) and sample_periods[sample_index] <= periods_done:
                    scheduled_balances.append(scheduled_balance)
                    projected_balances.append(projected_balance)
                    remaining_balances.append(projected_balance if i >= payments_made else scheduled_balance)
                    sample_index += 1
            
            project_dir = self.mortgage_folder(self.current_mortgage)

            # Build payment history rows (limit to last 5 rows)
            history_rows = []
            history_note = ""

            def col_value(row, name):
                try:
                    v = float(row[name]) if name in row.index else 0.0
                    return 0.0 if v != v else v  # NaN -> 0
                except (TypeError, ValueError):
                    return 0.0

            # Show the cost columns only when this mortgage uses them
            show_costs = any(self.details.get(k, 0) > 0 for k in ('annual_taxes', 'annual_insurance', 'monthly_pmi', 'monthly_hoa')) or \
                any(col in self.df.columns and float(pd.to_numeric(self.df[col], errors='coerce').fillna(0).sum()) > 0
                    for col in ('Taxes', 'Insurance', 'PMI', 'HOA'))
            extra_col = 'Extra_Payments' if 'Extra_Payments' in self.df.columns else 'Extra_Principal'
            show_extra_principal = extra_col in self.df.columns and \
                float(pd.to_numeric(self.df[extra_col], errors='coerce').fillna(0).sum()) > 0
            if not payment_history.empty:
                for _, row in payment_history.tail(5).iterrows():
                    date_value = row['Date']
                    if hasattr(date_value, 'strftime'):
                        date_only = date_value.strftime("%m/%d/%Y")
                    else:
                        date_only = str(date_value).split()[0]  # Extract date, exclude time
                    hist_row = [
                        f"{int(row['Payment'])}",
                        date_only,
                        f"${row['Payment_Amount']:,.2f}",
                    ]
                    if show_extra_principal:
                        hist_row.append(f"${col_value(row, extra_col):,.2f}")
                    if show_costs:
                        hist_row += [f"${col_value(row, c):,.2f}" for c in ('Taxes', 'Insurance', 'PMI', 'HOA')]
                    hist_row.append(f"${row['Balance']:,.2f}")
                    history_rows.append(hist_row)
                if len(payment_history) > 5:
                    history_note = "Showing last 5 payments only"
            else:
                history_note = "No payments made yet"

            report_date = datetime.now().strftime("%m/%d/%Y %H:%M:%S")
            self.save_owner_name()
            report_title = self.get_report_title()
            header_date = datetime.now().strftime("%B %d, %Y")
            output_pdf = self.report_file

            # Draw the report on one letter-size page with matplotlib (no LaTeX needed)
            try:
                fig = plt.figure(figsize=(8.5, 11))

                # Running header and footer, as in the earlier report
                fig.text(0.08, 0.965, report_title, fontsize=9, va='top')
                fig.text(0.92, 0.965, header_date, fontsize=9, va='top', ha='right')
                fig.add_artist(plt.Line2D([0.08, 0.92], [0.955, 0.955], color='black', linewidth=0.6))
                fig.text(0.92, 0.02, "1", fontsize=9, ha='right')

                # Title
                fig.text(0.5, 0.915, report_title, fontsize=18, fontweight='bold', ha='center', va='top')
                fig.text(0.5, 0.875, f"Generated on: {report_date}", fontsize=12, ha='center', va='top')

                # Loan summary (left)
                fig.text(0.27, 0.80, "Loan Summary", fontsize=14, fontweight='bold', ha='center', va='top')
                summary = [
                    ["Initial Balance", f"${initial_balance:,.2f}"],
                    ["Current Balance", f"${current_balance:,.2f}"],
                    ["Total Payments Made", f"${total_payments:,.2f}"],
                    ["Total Interest Paid", f"${total_interest:,.2f}"],
                    ["Interest Rate", self.format_rate()],
                    ["Term", f"{self.format_years()} years"],
                    ["Payment Frequency", self.frequency_label()],
                    ["Scheduled Payment", f"${self.scheduled_payment(initial_balance):,.2f}"],
                ]
                # Optional details are drawn in their own section below the payment history,
                # so the loan summary keeps its original size and readable text
                detail_rows = self.report_detail_rows(current_balance)
                ax_sum = fig.add_axes([0.07, 0.47, 0.40, 0.29])
                ax_sum.axis('off')
                t_sum = ax_sum.table(cellText=summary, colLabels=["Item", "Value"], loc='upper center', cellLoc='left', colLoc='left')
                t_sum.auto_set_font_size(False)
                t_sum.set_fontsize(10)
                t_sum.scale(1, 1.35)
                for (r_, c_), cell in t_sum.get_celld().items():
                    cell.set_edgecolor('none')
                    if r_ == 0:
                        cell.set_text_props(fontweight='bold')
                        cell.visible_edges = 'BT'
                    elif r_ == len(summary):
                        cell.visible_edges = 'B'
                    if r_ == 0 or r_ == len(summary):
                        cell.set_edgecolor('black')
                        cell.set_linewidth(0.8)

                # Balance chart (right), drawn on this page instead of a PNG file
                fig.text(0.73, 0.80, "Balance Over Time", fontsize=14, fontweight='bold', ha='center', va='top')
                ax_plot = fig.add_axes([0.57, 0.535, 0.35, 0.215])
                # Numeric year axis (categorical bar labels overlapped for longer terms)
                ax_plot.bar(years, remaining_balances, width=term_years / 20.0 * 0.4, color='lightgray', alpha=0.5, label='Remaining Balance')
                ax_plot.plot(years, scheduled_balances, color='blue', linewidth=2, label='Scheduled Payments', linestyle='-')
                ax_plot.plot(years, projected_balances, color='red', linewidth=2, label='Projected Payments', linestyle='--')
                ax_plot.xaxis.set_major_locator(plt.MaxNLocator(nbins=8))
                ax_plot.set_xlabel("Years", fontsize=8)
                ax_plot.set_ylabel("Amount (USD)", fontsize=8)
                ax_plot.set_xlim(0, term_years)  # Span the loan term
                ax_plot.set_ylim(0, max(220000, initial_balance * 1.1))
                ax_plot.tick_params(labelsize=7)
                ax_plot.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f"${x:,.0f}"))
                ax_plot.legend(fontsize=6)

                # Payment history (last 5 payments), moved down when loan details are shown above it
                fig.text(0.5, 0.275 if detail_rows else 0.45, "Payment History", fontsize=14, fontweight='bold', ha='center', va='top')
                ax_hist = fig.add_axes([0.12, 0.045 if detail_rows else 0.20, 0.76, 0.20 if detail_rows else 0.21])
                ax_hist.axis('off')
                if history_rows:
                    hist_labels = ["Pmt.", "Date", "Amt."]
                    if show_extra_principal:
                        hist_labels.append("Extra Princ.")
                    if show_costs:
                        hist_labels += ["Taxes", "Insurance", "PMI", "HOA"]
                    hist_labels.append("Bal.")
                    t_hist = ax_hist.table(cellText=history_rows, colLabels=hist_labels, loc='upper center', cellLoc='center', colLoc='center')
                    t_hist.auto_set_font_size(False)
                    t_hist.set_fontsize(9 if len(hist_labels) <= 5 else 8)
                    t_hist.scale(1, 1.5)
                    n_rows = len(history_rows)
                    for (r_, c_), cell in t_hist.get_celld().items():
                        cell.set_edgecolor('none')
                        if r_ == 0:
                            cell.set_text_props(fontweight='bold')
                            cell.visible_edges = 'BT'
                            cell.set_edgecolor('black')
                        elif r_ == n_rows:
                            cell.visible_edges = 'B'
                            cell.set_edgecolor('black')
                if history_note:
                    y_note = (0.275 if detail_rows else 0.45) - 0.04 - 0.028 * (len(history_rows) + 1) - 0.01
                    fig.text(0.5, y_note, history_note, fontsize=9, style='italic', ha='center', va='top')

                # Optional loan details, between the summary/chart and the payment history
                if detail_rows:
                    fig.text(0.5, 0.485, "Loan Details", fontsize=14, fontweight='bold', ha='center', va='top')
                    half = (len(detail_rows) + 1) // 2
                    columns = [detail_rows[:half], detail_rows[half:]]
                    for ci, rows_c in enumerate(columns):
                        if not rows_c:
                            continue
                        ax_det = fig.add_axes([0.08 + ci * 0.44, 0.295, 0.40, 0.16])
                        ax_det.axis('off')
                        t_det = ax_det.table(cellText=rows_c, colLabels=["Item", "Value"], loc='upper center',
                                             cellLoc='left', colLoc='left')
                        t_det.auto_set_font_size(False)
                        t_det.set_fontsize(9)
                        # Fixed row height (figure fraction) so the rows stay above the Payment History heading
                        row_h = 0.0165 / 0.16
                        for (r_, c_), cell in t_det.get_celld().items():
                            cell.set_height(row_h)
                            cell.set_edgecolor('none')
                            if r_ == 0:
                                cell.set_text_props(fontweight='bold')
                                cell.visible_edges = 'BT'
                            elif r_ == len(rows_c):
                                cell.visible_edges = 'B'
                            if r_ == 0 or r_ == len(rows_c):
                                cell.set_edgecolor('black')
                                cell.set_linewidth(0.8)

                # Write to a temp file first, then replace mortgage_report.pdf
                tmp_pdf = output_pdf + '.tmp'
                if full:
                    # Full Report: this summary page first, then every payment on extra pages
                    output_pdf = os.path.join(os.path.dirname(output_pdf), 'mortgage_report_full.pdf')
                    tmp_pdf = output_pdf + '.tmp'
                    self.write_full_report(fig, tmp_pdf, payment_history, show_costs,
                                           show_extra_principal, col_value, report_title, header_date)
                else:
                    fig.savefig(tmp_pdf, format='pdf')
                plt.close(fig)
            except Exception as e:
                messagebox.showerror("Error", f"Failed to generate PDF report: {str(e)}")
                return None

            # Delete existing mortgage_report.pdf to avoid WinError 183
            if os.path.exists(output_pdf):
                try:
                    os.remove(output_pdf)
                except PermissionError:
                    try:
                        os.remove(tmp_pdf)
                    except OSError:
                        pass
                    messagebox.showerror("Error", f"Cannot overwrite {output_pdf}. Please close any program (e.g., PDF viewer) using the file and try again.")
                    return None
            os.replace(tmp_pdf, output_pdf)
            if open_pdf:
                try:
                    if platform.system() == "Windows":
                        os.startfile(output_pdf)
                    elif platform.system() == "Darwin":
                        subprocess.run(['open', output_pdf], check=True)
                    else:
                        subprocess.run(['xdg-open', output_pdf], check=True)
                except Exception as e:
                    messagebox.showerror("Error", f"Failed to open PDF: {str(e)}")
            return output_pdf

        except Exception as e:
            messagebox.showerror("Error", f"Failed to generate report: {str(e)}")
            return None
            
    def write_full_report(self, summary_fig, tmp_full, payment_history, show_costs, show_extra_principal,
                          col_value, report_title, header_date):
        """Write the summary page followed by every recorded payment, about 32 payments per page"""
        extra_col = 'Extra_Payments' if 'Extra_Payments' in payment_history.columns else 'Extra_Principal'
        from matplotlib.backends.backend_pdf import PdfPages
        labels = ["Pmt.", "Date", "Amt."]
        if show_extra_principal:
            labels.append("Extra Princ.")
        if show_costs:
            labels += ["Taxes", "Insurance", "PMI", "HOA"]
        labels.append("Bal.")
        rows = []
        for _, row in payment_history.iterrows():
            date_value = row['Date']
            date_only = date_value.strftime("%m/%d/%Y") if hasattr(date_value, 'strftime') else str(date_value).split()[0]
            r_ = [f"{int(row['Payment'])}", date_only, f"${row['Payment_Amount']:,.2f}"]
            if show_extra_principal:
                r_.append(f"${col_value(row, extra_col):,.2f}")
            if show_costs:
                r_ += [f"${col_value(row, c):,.2f}" for c in ('Taxes', 'Insurance', 'PMI', 'HOA')]
            r_.append(f"${row['Balance']:,.2f}")
            rows.append(r_)
        per_page = 32
        pages = [rows[i:i + per_page] for i in range(0, len(rows), per_page)] or [[]]
        with PdfPages(tmp_full) as pdf:
            pdf.savefig(summary_fig)
            for pi, page_rows in enumerate(pages):
                fig = plt.figure(figsize=(8.5, 11))
                fig.text(0.08, 0.965, report_title, fontsize=9, va='top')
                fig.text(0.92, 0.965, header_date, fontsize=9, va='top', ha='right')
                fig.add_artist(plt.Line2D([0.08, 0.92], [0.955, 0.955], color='black', linewidth=0.6))
                fig.text(0.92, 0.02, str(pi + 2), fontsize=9, ha='right')
                fig.text(0.5, 0.915, "Full Payment History", fontsize=18, fontweight='bold', ha='center', va='top')
                fig.text(0.5, 0.875, f"All {len(rows)} payment(s), page {pi + 1} of {len(pages)}", fontsize=11, ha='center', va='top')
                ax = fig.add_axes([0.08, 0.05, 0.84, 0.80])
                ax.axis('off')
                if page_rows:
                    t = ax.table(cellText=page_rows, colLabels=labels, loc='upper center', cellLoc='center', colLoc='center')
                    t.auto_set_font_size(False)
                    t.set_fontsize(8 if len(labels) <= 5 else 7.5)
                    for (rr, cc), cell in t.get_celld().items():
                        cell.set_height(0.026)
                        cell.set_edgecolor('none')
                        if rr == 0:
                            cell.set_text_props(fontweight='bold')
                            cell.visible_edges = 'BT'
                            cell.set_edgecolor('black')
                        elif rr == len(page_rows):
                            cell.visible_edges = 'B'
                            cell.set_edgecolor('black')
                else:
                    fig.text(0.5, 0.8, "No payments made yet", fontsize=10, style='italic', ha='center')
                pdf.savefig(fig)
                plt.close(fig)

    def full_report(self):
        """Generate and open the Full Report: summary page plus every payment"""
        self.generate_pdf_report(open_pdf=True, full=True)

    def view_report(self):
        """View the existing report without regenerating it"""
        output_pdf = self.report_file
        if os.path.exists(output_pdf):
            try:
                if platform.system() == "Windows":
                    os.startfile(output_pdf)
                elif platform.system() == "Darwin":
                    subprocess.run(['open', output_pdf], check=True)
                else:
                    subprocess.run(['xdg-open', output_pdf], check=True)
            except Exception as e:
                messagebox.showerror("Error", f"Failed to open PDF: {str(e)}")
        else:
            messagebox.showwarning("Warning", "No report generated yet. Please submit a payment to generate a report.")

    def open_outlook_draft(self, recipient_email, subject, body, pdf_file, display=True):
        """Create a desktop Outlook draft with the PDF attached and show it. Never sends.
        Returns the attached file name. Raises an exception if Outlook automation fails."""
        if platform.system() != "Windows":
            raise RuntimeError("Desktop Outlook is only available on Windows.")
        import tempfile
        pdf_file = os.path.abspath(pdf_file)
        # Values go to PowerShell in a JSON file so quotes or special characters cannot break the script
        fd, info_path = tempfile.mkstemp(prefix="mortgage_outlook_", suffix=".json")
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump({'to': recipient_email, 'subject': subject, 'body': body, 'pdf': pdf_file}, f)
            script = (
                "$ErrorActionPreference = 'Stop'; "
                "$i = Get-Content -Raw -Encoding UTF8 -LiteralPath $env:MORTGAGE_OUTLOOK_INFO | ConvertFrom-Json; "
                "$o = New-Object -ComObject Outlook.Application; "
                "$m = $o.CreateItem(0); "
                "$m.To = [string]$i.to; $m.Subject = [string]$i.subject; $m.Body = [string]$i.body; "
                "[void]$m.Attachments.Add([string]$i.pdf); "
                "if ($m.Attachments.Count -lt 1) { throw 'The PDF was not attached.' }; "
                "$m.Save(); "
                + ("$m.Display(); " if display else "")
                + "Write-Output ('ATTACHED:' + $m.Attachments.Item(1).FileName + '|' + $m.EntryID)"
            )
            env = dict(os.environ, MORTGAGE_OUTLOOK_INFO=info_path)
            result = subprocess.run(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', script],
                capture_output=True, text=True, timeout=90, env=env,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        finally:
            try:
                os.remove(info_path)
            except OSError:
                pass
        for line in (result.stdout or '').splitlines():
            if line.startswith('ATTACHED:'):
                return line[len('ATTACHED:'):].strip().split('|')[0]
        raise RuntimeError((result.stderr or result.stdout or 'Outlook did not confirm the attachment.').strip()[:300])

    def send_email_report(self):
        """Open default email client with pre-filled email for manual attachment.
        If 'Use desktop Outlook' is checked, open an Outlook draft with the PDF attached instead."""
        try:
            recipient_email = self.email_entry.get()
            if not recipient_email:
                messagebox.showerror("Error", "Please enter an email address")
                return
            
            pdf_file = self.report_file
            if not os.path.exists(pdf_file):
                messagebox.showerror("Error", "No report generated yet. Please submit a payment to generate a report.")
                return
            
            # Construct mailto URL without attachment
            self.save_owner_name()
            report_title = self.get_report_title()
            subject = report_title
            use_outlook = bool(self.outlook_var.get())
            outlook_error = None
            if use_outlook:
                body = f"Please find the {report_title} attached."
                try:
                    attached = self.open_outlook_draft(recipient_email, subject, body, pdf_file)
                    messagebox.showinfo("Success", f"An Outlook draft was opened with {attached} attached. Review it and send it yourself.")
                    return
                except Exception as e:
                    outlook_error = str(e) or e.__class__.__name__

            body = f"Please find the {report_title} attached. Manually attach the file located at: {pdf_file}"
            mailto_url = f"mailto:{recipient_email}?subject={subject}&body={body}"
            
            # Open default email client
            webbrowser.open(mailto_url)
            if outlook_error:
                messagebox.showwarning("Outlook", f"Desktop Outlook could not attach the PDF, so the PDF was not attached.\n\n{outlook_error}\n\n"
                                       f"Your default email program was opened instead. Please attach {pdf_file} and send manually.")
            else:
                messagebox.showinfo("Success", f"Email client opened with report details. Please attach {pdf_file} and send manually.")
            
        except Exception as e:
            messagebox.showerror("Error", f"Failed to open email client: {str(e)}")
            try:
                os.remove(pdf_file)
            except:
                pass
            
    # ---------------- Taxes, insurance, PMI, HOA and loan details ----------------
    def parse_extra_principal(self):
        """The Extra Principal field was removed. Overpayment is the amount above the scheduled payment."""
        if not hasattr(self, "extra_entry"):
            return 0.0
        text = self.extra_entry.get().strip().replace('$', '').replace(',', '')
        if not text:
            return 0.0
        value = float(text)
        if value < 0 or value == float('inf'):
            raise ValueError("negative")
        return value

    def current_loan_balance(self):
        try:
            return float(self.df['Balance'].iloc[-1]) if not self.df.empty else self.starting_balance
        except Exception:
            return self.starting_balance

    def escrow_parts_now(self, balance=None):
        balance = self.current_loan_balance() if balance is None else balance
        return escrow_parts(self.details, self.starting_balance, balance, self.periods_per_year())

    def total_scheduled_payment(self, balance=None):
        """Scheduled principal and interest plus taxes, insurance, PMI and HOA for one payment"""
        return self.scheduled_payment() + sum(self.escrow_parts_now(balance).values())

    def show_payment_breakdown(self):
        parts = self.escrow_parts_now()
        if sum(parts.values()) <= 0:
            self.breakdown_var.set("")
            return
        freq = self.frequency_label().lower()
        text = (f"Per {freq} payment: principal & interest ${self.scheduled_payment():,.2f}"
                f" + taxes ${parts['taxes']:,.2f} + insurance ${parts['insurance']:,.2f}"
                f" + PMI ${parts['pmi']:,.2f} + HOA ${parts['hoa']:,.2f}"
                f" = ${self.total_scheduled_payment():,.2f}")
        if pmi_applies(self.details, self.starting_balance) and parts['pmi'] == 0 and self.details.get('pmi_auto_drop', True):
            text += "\nPMI has ended: the balance is at or below 80% of the home value."
        elif self.details.get('monthly_pmi', 0) > 0 and not pmi_applies(self.details, self.starting_balance):
            text += "\nPMI does not apply: the down payment is 20% or more."
        self.breakdown_var.set(text)

    def save_details(self, new_details):
        """Save the optional loan details for this mortgage (backed up first)"""
        old = self.current_terms()
        if not getattr(self, "terms_saved", True):
            self.details = dict(DETAIL_DEFAULTS, **new_details)
            return True
        self.create_backup(terms=old)
        self.details = dict(DETAIL_DEFAULTS, **new_details)
        if not self.save_loan_terms():
            self.details = {k: old[k] for k in DETAIL_DEFAULTS}
            return False
        self.show_payment_breakdown()
        self.generate_pdf_report(open_pdf=False)
        return True

    def open_details_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Taxes, Insurance & Loan Details")
        dialog.transient(self.root)
        dialog.grab_set()
        fields = [
            ('purchase_price', "Purchase Price ($):"),
            ('down_payment', "Down Payment ($):"),
            ('annual_taxes', "Property Taxes (yearly $):"),
            ('annual_insurance', "Homeowners Insurance (yearly $):"),
            ('monthly_pmi', "PMI (monthly $):"),
            ('monthly_hoa', "HOA Dues (monthly $):"),
            ('start_date', "Start Date (MM/DD/YYYY):"),
            ('lender', "Lender Name:"),
        ]
        tk.Label(dialog, text=f"Optional details for {self.mortgage_name(self.current_mortgage)}. Leave blank if not used.",
                 font=("Arial", 9, "italic")).grid(row=0, column=0, columnspan=2, padx=10, pady=8)
        entries = {}
        for i, (key, label) in enumerate(fields, start=1):
            tk.Label(dialog, text=label).grid(row=i, column=0, padx=10, pady=4, sticky="w")
            e = tk.Entry(dialog, width=24)
            e.grid(row=i, column=1, padx=10, pady=4, sticky="w")
            value = self.details.get(key, '')
            if key not in ('start_date', 'lender'):
                value = f"{value:.2f}" if value else ""
            e.insert(0, value)
            entries[key] = e
        drop_var = tk.BooleanVar(value=bool(self.details.get('pmi_auto_drop', True)))
        tk.Checkbutton(dialog, text="Drop PMI once the balance reaches 80% of the home value",
                       variable=drop_var).grid(row=len(fields) + 1, column=0, columnspan=2, padx=10, pady=4, sticky="w")
        tk.Label(dialog, text="Home value = purchase price, or loan amount + down payment.\n"
                              "If the down payment is 20% or more of the price, PMI is not charged.\n"
                              "Taxes, insurance, PMI and HOA are added to each payment.",
                 justify="left", font=("Arial", 8)).grid(row=len(fields) + 2, column=0, columnspan=2, padx=10, pady=4, sticky="w")

        def save():
            new = {}
            for key, label in fields:
                text = entries[key].get().strip()
                if key in ('start_date', 'lender'):
                    new[key] = text
                    continue
                text = text.replace('$', '').replace(',', '')
                if not text:
                    new[key] = 0.0
                    continue
                try:
                    value = float(text)
                except ValueError:
                    messagebox.showerror("Error", f"{label} must be a number.", parent=dialog)
                    return
                if value < 0 or value == float('inf'):
                    messagebox.showerror("Error", f"{label} cannot be negative.", parent=dialog)
                    return
                new[key] = value
            if new['start_date']:
                try:
                    new['start_date'] = datetime.strptime(new['start_date'], "%m/%d/%Y").strftime("%m/%d/%Y")
                except ValueError:
                    messagebox.showerror("Error", "Start date must be MM/DD/YYYY.", parent=dialog)
                    return
            new['pmi_auto_drop'] = bool(drop_var.get())
            if self.save_details(new):
                dialog.destroy()

        buttons = tk.Frame(dialog)
        buttons.grid(row=len(fields) + 3, column=0, columnspan=2, pady=10)
        tk.Button(buttons, text="Save", command=save).pack(side="left", padx=20)
        tk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="left", padx=20)

    # ---------------- Quick calculator (nothing is saved) ----------------
    def open_calculator(self):
        win = tk.Toplevel(self.root)
        win.title("Quick Mortgage Calculator")
        win.transient(self.root)
        labels = [
            ('amount', "Loan Amount ($):"),
            ('rate', "Interest Rate (%):"),
            ('term', "Term (Years):"),
            ('taxes', "Property Taxes (yearly $, optional):"),
            ('insurance', "Homeowners Insurance (yearly $, optional):"),
            ('pmi', "PMI (monthly $, optional):"),
            ('hoa', "HOA Dues (monthly $, optional):"),
            ('price', "Purchase Price ($, optional):"),
            ('down', "Down Payment ($, optional):"),
            ('extra', "Extra Principal per Payment ($, optional):"),
        ]
        entries = {}
        for i, (key, label) in enumerate(labels):
            tk.Label(win, text=label).grid(row=i, column=0, padx=10, pady=3, sticky="w")
            e = tk.Entry(win, width=18)
            e.grid(row=i, column=1, padx=10, pady=3, sticky="w")
            entries[key] = e
        entries['amount'].insert(0, f"{self.starting_balance:.2f}")
        entries['rate'].insert(0, self.format_rate().rstrip('%'))
        entries['term'].insert(0, self.format_years())
        row_f = len(labels)
        tk.Label(win, text="Payment Frequency:").grid(row=row_f, column=0, padx=10, pady=3, sticky="w")
        freq_var = tk.StringVar(value=self.frequency_label())
        ttk.Combobox(win, textvariable=freq_var, state="readonly", width=15,
                     values=[self.FREQUENCY_LABELS[f] for f in self.FREQUENCIES]).grid(row=row_f, column=1, padx=10, pady=3, sticky="w")
        drop_var = tk.BooleanVar(value=True)
        tk.Checkbutton(win, text="Drop PMI at 80% of home value", variable=drop_var).grid(
            row=row_f + 1, column=0, columnspan=2, padx=10, pady=3, sticky="w")

        result_var = tk.StringVar(value="Enter the loan and press Calculate. Nothing here is saved.")
        tk.Label(win, textvariable=result_var, justify="left", font=("Arial", 9)).grid(
            row=0, column=2, columnspan=4, padx=10, pady=6, sticky="nw")
        columns = ('year', 'principal', 'interest', 'extra', 'escrow', 'balance')
        tree = ttk.Treeview(win, columns=columns, show='headings', height=16)
        for col, head, width in [('year', 'Year', 50), ('principal', 'Principal', 100), ('interest', 'Interest', 100),
                                 ('extra', 'Extra Princ.', 90), ('escrow', 'Tax/Ins/PMI/HOA', 120), ('balance', 'End Balance', 110)]:
            tree.heading(col, text=head)
            tree.column(col, width=width, anchor='e' if col != 'year' else 'center')
        tree.grid(row=2, column=2, columnspan=4, rowspan=row_f, padx=10, pady=6, sticky="nsew")

        def number(key, default=0.0):
            text = entries[key].get().strip().replace('$', '').replace(',', '').rstrip('%').strip()
            if not text:
                return default
            value = float(text)
            if value < 0 or value == float('inf'):
                raise ValueError(key)
            return value

        def calculate(event=None):
            try:
                amount = number('amount')
                rate = number('rate') / 100
                term = number('term')
                if amount <= 0 or term <= 0 or term > 50:
                    raise ValueError("range")
                details = {
                    'annual_taxes': number('taxes'), 'annual_insurance': number('insurance'),
                    'monthly_pmi': number('pmi'), 'monthly_hoa': number('hoa'),
                    'purchase_price': number('price'), 'down_payment': number('down'),
                    'pmi_auto_drop': bool(drop_var.get()),
                }
                extra = number('extra')
            except ValueError:
                result_var.set("Check the entries: amounts must be numbers of zero or more,\n"
                               "and the loan amount and term (up to 50 years) must be above zero.")
                return
            freq = next((k for k, v in self.FREQUENCY_LABELS.items() if v == freq_var.get()), 'biweekly')
            ppy = self.FREQUENCIES[freq]
            p_and_i, rows, totals = amortization_by_year(amount, rate, term, ppy, details, extra)
            parts = escrow_parts(details, amount, amount, ppy)
            escrow = sum(parts.values())
            lines = [
                f"Principal & interest per {self.FREQUENCY_LABELS[freq].lower()} payment: ${p_and_i:,.2f}",
                f"Taxes ${parts['taxes']:,.2f} + insurance ${parts['insurance']:,.2f} + PMI ${parts['pmi']:,.2f} + HOA ${parts['hoa']:,.2f} = ${escrow:,.2f}",
                f"Total per payment: ${p_and_i + escrow:,.2f}" + (f" + ${extra:,.2f} extra principal" if extra else ""),
                f"Payments: {totals['payments']} over {len(rows)} year(s). Total interest: ${totals['interest']:,.2f}",
                f"Total paid: ${totals['paid']:,.2f}",
            ]
            if details['monthly_pmi'] > 0 and not pmi_applies(details, amount):
                lines.append("PMI not charged: down payment is 20% or more.")
            result_var.set("\n".join(lines))
            tree.delete(*tree.get_children())
            for r_ in rows:
                tree.insert('', 'end', values=(
                    r_['year'], f"${r_['principal']:,.2f}", f"${r_['interest']:,.2f}", f"${r_['extra']:,.2f}",
                    f"${r_['taxes'] + r_['insurance'] + r_['pmi'] + r_['hoa']:,.2f}", f"${r_['balance']:,.2f}"))

        tk.Button(win, text="Calculate", command=calculate).grid(row=row_f + 2, column=0, columnspan=2, pady=8)
        for e in entries.values():
            e.bind("<Return>", calculate)
        entries['amount'].focus_set()

    def report_detail_rows(self, balance):
        """Optional loan summary rows for the report; only details that are set are shown"""
        d = self.details
        rows = []
        if d.get('lender'):
            rows.append(["Lender", d['lender'][:28]])
        if d.get('start_date'):
            rows.append(["Start Date", d['start_date']])
        if d.get('purchase_price', 0) > 0:
            rows.append(["Purchase Price", f"${d['purchase_price']:,.2f}"])
        if d.get('down_payment', 0) > 0:
            rows.append(["Down Payment", f"${d['down_payment']:,.2f}"])
        parts = self.escrow_parts_now(balance)
        labels = [('taxes', 'annual_taxes', "Taxes (per payment)"), ('insurance', 'annual_insurance', "Insurance (per payment)"),
                  ('pmi', 'monthly_pmi', "PMI (per payment)"), ('hoa', 'monthly_hoa', "HOA (per payment)")]
        if any(d.get(k, 0) > 0 for _, k, _ in labels):
            for part, key, label in labels:
                if d.get(key, 0) > 0:
                    rows.append([label, f"${parts[part]:,.2f}"])
            rows.append(["Total per Payment", f"${self.scheduled_payment() + sum(parts.values()):,.2f}"])
            paid = self.df[self.df['Payment_Amount'] > 0] if not self.df.empty else self.df
            for col, label in [('Taxes', "Total Taxes Paid"), ('Insurance', "Total Insurance Paid"),
                               ('PMI', "Total PMI Paid"), ('HOA', "Total HOA Paid")]:
                if col in paid.columns and not paid.empty:
                    total = float(pd.to_numeric(paid[col], errors='coerce').fillna(0).sum())
                    if total > 0:
                        rows.append([label, f"${total:,.2f}"])
        extra_col = 'Extra_Payments' if 'Extra_Payments' in self.df.columns else 'Extra_Principal'
        if extra_col in self.df.columns and not self.df.empty:
            extra = float(pd.to_numeric(self.df[extra_col], errors='coerce').fillna(0).sum())
            if extra > 0:
                rows.append(["Extra Principal Paid", f"${extra:,.2f}"])
        return rows

    def backup_terms_path(self, backup_path):
        return backup_path[:-len('.xlsx')] + '.terms.json'

    def create_backup(self, terms=None):
        """Create a timestamped backup of this mortgage's Excel file and loan terms"""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_file = os.path.join(self.backup_dir, f"mortgage_data_{timestamp}.xlsx")
        n = 1
        while os.path.exists(backup_file):
            backup_file = os.path.join(self.backup_dir, f"mortgage_data_{timestamp}_{n}.xlsx")
            n += 1
        try:
            shutil.copy2(self.excel_file, backup_file)
            self.write_terms_file(self.backup_terms_path(backup_file), self.current_terms() if terms is None else terms)
            return backup_file
        except Exception as e:
            messagebox.showerror("Error", f"Failed to create backup: {str(e)}")
            return None

    def apply_terms(self, terms):
        self.starting_balance = terms['starting_balance']
        self.annual_rate = terms['annual_rate']
        self.term_years = terms['term_years']
        self.frequency = terms['frequency']
        self.details = {k: terms.get(k, v) for k, v in DETAIL_DEFAULTS.items()}
        self.total_periods = self.total_periods_for()

    def restore_from_backup(self, selected_backup):
        """Restore this mortgage's payment data and the loan terms saved with that backup"""
        # Keep the current state so the restore can be undone
        self.create_backup()
        shutil.copy2(selected_backup, self.excel_file)
        terms_path = self.backup_terms_path(selected_backup)
        if os.path.exists(terms_path):
            self.apply_terms(self.read_terms_file(terms_path))
            self.save_loan_terms()
            terms_note = "Loan terms from the backup were restored too."
        else:
            terms_note = ("This backup was made before backups included loan terms, "
                          "so the current loan terms were kept.")
        self.load_data()
        self.show_loan_terms()
        self.generate_pdf_report(open_pdf=False)
        return terms_note
            
    def restore_backup(self):
        """Restore a selected backup file with verification using a dropdown"""
        backup_files = [f for f in os.listdir(self.backup_dir) if f.startswith("mortgage_data_") and f.endswith(".xlsx")]
        if not backup_files:
            messagebox.showerror("Error", "No backups available to restore.")
            return
            
        # Gather backup details
        backup_options = []
        for backup_file in backup_files:
            backup_path = os.path.join(self.backup_dir, backup_file)
            try:
                df = pd.read_excel(backup_path)
                last_payment = df['Payment'].iloc[-1] if not df.empty and 'Payment' in df.columns else "N/A"
                timestamp = backup_file.replace("mortgage_data_", "").replace(".xlsx", "")
                terms_path = self.backup_terms_path(backup_path)
                if os.path.exists(terms_path):
                    t = self.read_terms_file(terms_path)
                    terms_text = f", Rate: {self.format_rate(t['annual_rate'])}"
                else:
                    terms_text = ", Rate: not saved"
                backup_options.append((f"{timestamp} (Last Payment: {last_payment}{terms_text})", backup_path))
            except Exception:
                backup_options.append((f"{backup_file} (Corrupted)", backup_path))
        
        if not backup_options:
            messagebox.showerror("Error", "No valid backups to restore.")
            return
            
        # Create a dropdown dialog
        restore_dialog = tk.Toplevel(self.root)
        restore_dialog.title("Restore Backup")
        restore_dialog.geometry("400x200")  # Widened to 400
        restore_dialog.transient(self.root)
        restore_dialog.grab_set()

        tk.Label(restore_dialog, text="Select a backup to restore:").pack(pady=10)
        combo = ttk.Combobox(restore_dialog, values=[opt[0] for opt in backup_options], state="readonly", width=50)  # Widened to 50
        combo.pack(pady=10)
        combo.set(backup_options[0][0])  # Default to first option

        def on_restore():
            selected_option = combo.get()
            selected_backup = next((opt[1] for opt in backup_options if opt[0] == selected_option), None)
            if selected_backup:
                confirm = messagebox.askyesno("Confirm Restore", f"Restore from {os.path.basename(selected_backup)} (Last Payment: {selected_option.split('Last Payment: ')[1].replace(')', '')})? This will overwrite current data.")
                if confirm:
                    try:
                        terms_note = self.restore_from_backup(selected_backup)
                        messagebox.showinfo("Success", f"Restored from backup: {os.path.basename(selected_backup)}\n{terms_note}")
                        restore_dialog.destroy()
                    except Exception as e:
                        messagebox.showerror("Error", f"Failed to restore backup: {str(e)}")
                else:
                    messagebox.showinfo("Cancelled", "Restore operation cancelled.")
            else:
                messagebox.showerror("Error", "Invalid backup selection.")
            restore_dialog.destroy()

        tk.Button(restore_dialog, text="Restore", command=on_restore).pack(pady=10)
        tk.Button(restore_dialog, text="Cancel", command=restore_dialog.destroy).pack(pady=10)

    # ---------------- Archive and delete ----------------
    def archive_root(self):
        return os.path.join(self.mortgages_dir, 'archive')

    def archived_list(self):
        archived = self.mortgage_index.setdefault('archived', [])
        if not isinstance(archived, list):
            archived = []
            self.mortgage_index['archived'] = archived
        return archived

    def archives_exist(self):
        """True if any mortgage has been archived (archive list or archive folders)."""
        if self.mortgage_index.get('archived'):
            return True
        root = self.archive_root()
        return os.path.isdir(root) and any(os.path.isdir(os.path.join(root, n)) for n in os.listdir(root))

    def next_mortgage_id(self):
        """Next free mortgage_N id, not used by an active or an archived mortgage folder."""
        n = 1
        while (os.path.exists(self.mortgage_folder(f'mortgage_{n}'))
               or os.path.exists(os.path.join(self.archive_root(), f'mortgage_{n}'))):
            n += 1
        return f'mortgage_{n}'

    def create_blank_mortgage(self):
        """Add a new blank mortgage with no saved loan terms and make it current. Returns its id."""
        new_id = self.next_mortgage_id()
        os.makedirs(os.path.join(self.mortgage_folder(new_id), 'backups'), exist_ok=True)
        names = {m['name'].lower() for m in self.mortgage_index['mortgages']}
        name, n = 'Mortgage 1', 1
        while name.lower() in names:
            n += 1
            name = f'Mortgage {n}'
        self.mortgage_index['mortgages'].append({'id': new_id, 'name': name})
        self.mortgage_index['current'] = new_id
        self.write_index()
        return new_id

    def distinct_mortgage_name(self, name):
        """Return name, or a variant that no active mortgage uses."""
        names = {m['name'].lower() for m in self.mortgage_index['mortgages']}
        if name.lower() not in names:
            return name
        candidate = f'{name} (restored)'
        n = 2
        while candidate.lower() in names:
            candidate = f'{name} (restored {n})'
            n += 1
        return candidate

    def load_mortgage_into_window(self, mortgage_id):
        """Point the app at a mortgage and reload its terms, owner name, data and report."""
        self.set_mortgage_paths(mortgage_id)
        self.mortgage_index['current'] = mortgage_id
        self.write_index()
        self.load_loan_terms()
        self.initialize_excel()
        self.load_data()
        self.show_loan_terms()
        self.owner_entry.delete(0, tk.END)
        self.owner_entry.insert(0, self.load_owner_name())
        self.payment_entry.delete(0, tk.END)
        if hasattr(self, "extra_entry"):
            self.extra_entry.delete(0, tk.END)
        self.refresh_mortgage_list()
        self.show_payment_breakdown()
        self.generate_pdf_report(open_pdf=False)

    def archive_current_mortgage(self, parent=None):
        """Move the current mortgage's folder to mortgages\\archive and take it off the list."""
        parent = parent or self.root
        mortgage_id = self.current_mortgage
        name = self.mortgage_name(mortgage_id)
        if not self.confirm_leave_unsaved():
            return False
        if not messagebox.askyesno(
            "Archive Mortgage",
            f"Archive '{name}'?\n\nIt will be removed from the mortgage list and kept in the archive "
            "with its payment history, loan terms, backups and report. "
            "You can restore it later from Manage.",
            parent=parent,
        ):
            return False
        self.save_owner_name()
        src = self.mortgage_folder(mortgage_id)
        os.makedirs(self.archive_root(), exist_ok=True)
        folder_name, n = mortgage_id, 2
        while os.path.exists(os.path.join(self.archive_root(), folder_name)):
            folder_name = f'{mortgage_id}_{n}'
            n += 1
        dst = os.path.join(self.archive_root(), folder_name)
        try:
            if os.path.isdir(src):
                shutil.move(src, dst)
            else:
                os.makedirs(os.path.join(dst, 'backups'), exist_ok=True)
        except (OSError, shutil.Error) as e:
            messagebox.showerror("Error", f"Could not archive '{name}': {str(e)}\n\n"
                                 "Close any open report or spreadsheet for this mortgage and try again.",
                                 parent=parent)
            return False
        self.mortgage_index['mortgages'] = [m for m in self.mortgage_index['mortgages'] if m['id'] != mortgage_id]
        self.archived_list().append({
            'id': mortgage_id,
            'name': name,
            'folder': folder_name,
            'archived': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        })
        remaining = self.mortgage_index['mortgages']
        if remaining:
            next_id = remaining[0]['id']
        else:
            next_id = self.create_blank_mortgage()
        self.write_index()
        self.load_mortgage_into_window(next_id)
        return True

    def restore_archived_mortgage(self, entry, parent=None):
        """Move an archived mortgage back to the active list with its files. Returns the name used."""
        parent = parent or self.root
        name = entry.get('name') or entry.get('id')
        src = os.path.join(self.archive_root(), entry.get('folder') or entry.get('id'))
        if not self.confirm_leave_unsaved():
            return None
        self.save_owner_name()
        active_ids = {m['id'] for m in self.mortgage_index['mortgages']}
        new_id = entry.get('id') or 'mortgage_1'
        if new_id in active_ids or os.path.exists(self.mortgage_folder(new_id)):
            new_id = self.next_mortgage_id()
        dst = self.mortgage_folder(new_id)
        try:
            if os.path.isdir(src):
                shutil.move(src, dst)
            else:
                os.makedirs(os.path.join(dst, 'backups'), exist_ok=True)
        except (OSError, shutil.Error) as e:
            messagebox.showerror("Error", f"Could not restore '{name}': {str(e)}", parent=parent)
            return None
        used_name = self.distinct_mortgage_name(name)
        self.mortgage_index['archived'] = [a for a in self.archived_list() if a is not entry]
        self.mortgage_index['mortgages'].append({'id': new_id, 'name': used_name})
        self.write_index()
        self.load_mortgage_into_window(new_id)
        return used_name

    def delete_archived_mortgage(self, entry, parent=None):
        """Permanently delete an archived mortgage after a warning that defaults to No."""
        parent = parent or self.root
        name = entry.get('name') or entry.get('id')
        if not messagebox.askyesno(
            "Delete Mortgage Permanently",
            f"Permanently delete the archived mortgage '{name}'?\n\n"
            "Its payment history, loan terms, owner name, backups and report will be permanently removed. "
            "This cannot be undone.\n\nDelete it?",
            icon=messagebox.WARNING,
            default=messagebox.NO,
            parent=parent,
        ):
            return False
        folder = os.path.join(self.archive_root(), entry.get('folder') or entry.get('id'))
        try:
            if os.path.isdir(folder):
                shutil.rmtree(folder)
        except OSError as e:
            messagebox.showerror("Error", f"Could not delete '{name}': {str(e)}", parent=parent)
            return False
        self.mortgage_index['archived'] = [a for a in self.archived_list() if a is not entry]
        self.write_index()
        return True

    def open_manage_dialog(self):
        """Secondary window for archiving the current mortgage, and restoring or deleting archived ones."""
        dialog = tk.Toplevel(self.root)
        dialog.title("Manage Mortgages")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)

        current_var = tk.StringVar()
        tk.Label(dialog, textvariable=current_var, font=("Arial", 10, "bold")).pack(anchor="w", padx=14, pady=(12, 4))
        top = tk.Frame(dialog)
        top.pack(fill="x", padx=14)
        tk.Label(top, text="Archiving keeps all of its files and removes it\nfrom the mortgage list. It can be restored later.",
                 justify="left").pack(side="left")
        archive_button = tk.Button(top, text="Archive This Mortgage", width=20)
        archive_button.pack(side="right", padx=(10, 0))

        ttk.Separator(dialog, orient="horizontal").pack(fill="x", padx=14, pady=10)
        tk.Label(dialog, text="Archived mortgages:").pack(anchor="w", padx=14)
        list_frame = tk.Frame(dialog)
        list_frame.pack(fill="both", padx=14, pady=4)
        archive_list = tk.Listbox(list_frame, width=52, height=8, exportselection=False)
        scroll = tk.Scrollbar(list_frame, orient="vertical", command=archive_list.yview)
        archive_list.configure(yscrollcommand=scroll.set)
        archive_list.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        shown = []

        def refresh():
            current_var.set(f"Current mortgage: {self.mortgage_name(self.current_mortgage)}")
            archive_list.delete(0, tk.END)
            shown.clear()
            for a in self.archived_list():
                shown.append(a)
                when = a.get('archived', '')
                archive_list.insert(tk.END, f"{a.get('name', a.get('id'))}" + (f"   (archived {when})" if when else ""))
            if not shown:
                archive_list.insert(tk.END, "(none)")
                archive_list.itemconfig(0, fg="gray")

        def selected():
            sel = archive_list.curselection()
            if not sel or sel[0] >= len(shown):
                messagebox.showinfo("Archived Mortgages", "Select an archived mortgage first.", parent=dialog)
                return None
            return shown[sel[0]]

        def do_archive():
            self.archive_current_mortgage(parent=dialog)
            refresh()

        def do_restore():
            entry = selected()
            if entry is None:
                return
            old_name = entry.get('name')
            used = self.restore_archived_mortgage(entry, parent=dialog)
            refresh()
            if used and used != old_name:
                messagebox.showinfo("Restored", f"'{old_name}' was restored as '{used}' because an active "
                                    "mortgage already uses that name.", parent=dialog)

        def do_delete():
            entry = selected()
            if entry is None:
                return
            self.delete_archived_mortgage(entry, parent=dialog)
            refresh()

        archive_button.configure(command=do_archive)
        bottom = tk.Frame(dialog)
        bottom.pack(fill="x", padx=14, pady=(6, 12))
        # Delete is deliberately small, plain and set apart from the other buttons.
        tk.Button(bottom, text="Delete permanently...", command=do_delete, font=("Arial", 8),
                  fg="#666666", relief="flat", borderwidth=0).pack(side="left")
        tk.Button(bottom, text="Close", command=dialog.destroy, width=10).pack(side="right")
        tk.Button(bottom, text="Restore Selected", command=do_restore, width=16).pack(side="right", padx=8)
        refresh()
        return dialog

if __name__ == "__main__":
    root = tk.Tk()
    app = MortgageMoratoriumGUI(root, generate_report_on_start=True)
    root.mainloop()
