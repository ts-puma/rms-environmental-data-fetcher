'''
Rotronic RMS Data Fetcher
Author: Tian Sin CHONG
Description: 
This script is a user-friendly tool to fetch temperature, humidity, and pressure data from the 
Rotronic RMS system.
Change Log:
- v1.00: Initial release with core functionality.
- v1.01: 
-> Added error handling for network issues and invalid room selection using truststore instead of 
disabling SSL warnings (by using verify=False) for requests. Added icon support. Updated comments for clarity.
-> Replaced pyperclip with native tkinter clipboard functions to eliminate external dependencies. 
-> Replaced toast notifications with messagebox popups for better reliability across different Windows versions. Updated comments and variable names for better readability.
-> Removed hardcoded credentials and replaced them with .env file support for better security.
'''


# --- STEP 1: IMPORTING THE NECESSARY TOOLS ---
import os              # Used to check if our cookie file exists on your laptop
from dotenv import load_dotenv # Used to load environment variables from a .env file (if you choose to use one instead of hardcoding credentials)
load_dotenv() # Load the proxy settings from the .env file immediately!

# Inject Windows OS certificates into Python's SSL module
import truststore
truststore.inject_into_ssl()

import json            # Used to save and read the cookies, and parse the server data
import threading       # Used to run slow tasks (like scraping) in the background so the GUI doesn't freeze
import tkinter as tk   # The core library that builds the windows, buttons, and dropdowns
from tkinter import ttk, messagebox # Adds modern-looking widgets and error popups
import requests        # The library that talks to the server to get our data lightning fast
from playwright.sync_api import sync_playwright # The library that drives the invisible browser to log in


# --- STEP 2: CONFIGURATION VARIABLES ---
# Think of these as the master settings for your script. 
LOGIN_URL = "https://rms.rotronic.com/RMS/Login.aspx?ReturnUrl=%2fRMS%2f" # <- UPDATE THIS: Where the username/password goes
TARGET_URL = "https://rms.rotronic.com/RMS/Layout.aspx/GetLabels" # The hidden API we discovered
COMPANY_ID = os.getenv("RMS_COMPANY_ID") # <- UPDATE THIS: Your login ID
USER_NAME = os.getenv("RMS_USERNAME")              
PASSWORD = os.getenv("RMS_PASSWORD")                      # <- UPDATE THIS: Your login password
COOKIE_FILE = "company_cookies.json"            # The name of the file where we save our "VIP pass"

# This dictionary tells the script which secret 'code' (payload) belongs to which floor.
FLOORS = {
    "Level 5": {"group": 4768},
    "Level 4": {"group": 4767}
}
DEFAULT_FLOOR = "Level 5" # The floor that loads automatically when you open the app

# These global variables act as temporary storage boxes for the data we pull from the server.
current_floor_data = {}
global_pressure = "N/A"

# --- STEP 3: AUTHENTICATION (Getting the VIP Pass) ---

def load_cookies():
    """Checks your laptop to see if you already have saved cookies."""
    if os.path.exists(COOKIE_FILE):
        with open(COOKIE_FILE, "r") as f:
            return json.load(f) # Read the file and turn it back into a Python dictionary
    return None

def save_cookies(cookies):
    """Saves fresh cookies to your laptop so you don't have to log in again next time."""
    with open(COOKIE_FILE, "w") as f:
        json.dump(cookies, f) # Write the dictionary into a text file

def authenticate_with_playwright():
    """
    This is the heavy lifter. It opens an invisible Chrome browser, 
    types in your credentials, clicks login, and steals the session cookies.
    """
    update_status("Launching browser for authentication... Please wait.")
    try:
        # Start the Playwright tool
        with sync_playwright() as p:
            # Using built-in Microsoft Edge with headless=True 
            # means the browser is completely invisible
            browser = p.chromium.launch(headless=True, channel="msedge")
            context = browser.new_context()
            page = context.new_page()

            # Navigate to the login screen
            page.goto(LOGIN_URL)
            
            # Find the input boxes and fill them out. 
            # Note: You might need to change 'company_id' and 'password' if your website uses different names!
            page.locator("#CompanyName").fill(COMPANY_ID)
            page.locator("#UserName").fill(USER_NAME)
            page.locator("#Password").fill(PASSWORD)
            page.locator("#LoginButton").click()
            
            # Wait until the website stops loading and settles down
            page.wait_for_load_state("networkidle")

            # Grab the cookies from the browser
            playwright_cookies = context.cookies()
            browser.close() # Close the heavy browser to save memory

            # Strip out all the extra junk and just save the key-value pairs we need
            requests_cookies = {c['name']: c['value'] for c in playwright_cookies}
            save_cookies(requests_cookies)
            
            # Hide the "Authenticate Now" button because we succeeded
            root.after(0, btn_auth.pack_forget)
            
            # Start the data fetching process again now that we are logged in
            root.after(0, lambda: threading.Thread(target=fetch_and_parse_floor, args=(floor_var.get(),)).start())
            
    except Exception as e:
        # If the internet is down or the website changed, show an error
        update_status("Authentication failed. Check credentials or network.")
        # Force the exact error to pop up on your screen!
        root.after(0, lambda err=e: messagebox.showerror("Debug Error", f"Auth Error: {err}"))

# --- STEP 4: FETCHING & PARSING THE DATA ---

def fetch_and_parse_floor(floor_name):
    """
    This function uses the 'requests' library to ask the server for data.
    It runs in the background so it doesn't freeze the GUI.
    """
    global current_floor_data, global_pressure
    
    update_status(f"Fetching data for {floor_name}...")
    disable_ui() # Gray out the buttons while we work
    
    # 1. Grab our VIP pass (cookies)
    cookies = load_cookies()
    if not cookies:
        prompt_authentication() # If no pass, ask the user to log in
        return

    # 2. Start a session and attach the VIP pass
    session = requests.Session()
    session.cookies.update(cookies)
    
    # Get the correct payload (e.g., {"group": 4768}) for the selected floor
    payload = FLOORS[floor_name]

    try:
        # 3. Ask the server for the data! (Using POST because we are sending a payload)
        response = session.post(TARGET_URL, json=payload)
        
        # Check if our VIP pass expired (The server kicks us to the login page)
        if response.status_code in [401, 403] or "login" in response.url.lower():
            prompt_authentication()
            return
            
        response.raise_for_status() # Make sure we didn't get a 404 or 500 error
        
        # 4. Turn the server's response into a Python dictionary
        data = response.json()
        
        # Clear out the old floor data
        current_floor_data.clear()
        
        # Dig deep into the JSON to find the list of actual sensor readings
        labels = data.get("d", {}).get("Labels", [])
        
        # 5. Loop through every single reading and sort them
        for item in labels:
            name = item.get("Name")
            if not name:
                continue # Skip the empty visual headers
                
            value = item.get("Text", "")
            unit = item.get("Unit", "")
            reading = f"{value}{unit}".strip() # Combine them (e.g., "26.8" + "°C")
            
            # If it's the Barometric Pressure, save it globally and skip to the next item
            if "Pressure" in name or "pressure" in name:
                global_pressure = value 
                continue
                
            # Extract the base room name (e.g., "Workshop (H)..." becomes just "Workshop")
            base_name = name.split(" (")[0]
            
            # Create a slot for this room if we haven't seen it yet
            if base_name not in current_floor_data:
                current_floor_data[base_name] = {"T": "N/A", "H": "N/A"}
                
            # Put the Temperature or Humidity in the correct slot
            if "(T)" in name:
                current_floor_data[base_name]["T"] = reading
            elif "(H)" in name:
                current_floor_data[base_name]["H"] = reading

        # 6. Get all the clean room names we just found
        locations = list(current_floor_data.keys())
        
        # Safely tell the GUI to update Dropdown 2 with our new rooms
        root.after(0, lambda: update_location_dropdown(locations))
        
    except Exception as e:
        update_status("Error fetching data.")
        root.after(0, lambda err=e: messagebox.showerror("Debug Error", f"Fetch Error: {err}"))
        root.after(0, enable_ui)

# --- STEP 5: GUI HELPERS (Safe Communication) ---
# Because tkinter runs on a main thread, background threads must use 'root.after(0, ...)' 
# to safely talk to the GUI without causing a crash.

def update_status(msg):
    """Changes the small text at the bottom of the window."""
    root.after(0, lambda: lbl_status.config(text=msg))

def disable_ui():
    """Grays out everything so the user can't click while we are downloading."""
    root.after(0, lambda: combo_floor.config(state="disabled"))
    root.after(0, lambda: combo_location.config(state="disabled"))
    root.after(0, lambda: btn_submit.config(state="disabled"))

def enable_ui():
    """Turns everything back on once downloading is done."""
    root.after(0, lambda: combo_floor.config(state="readonly"))
    root.after(0, lambda: combo_location.config(state="readonly"))
    root.after(0, lambda: btn_submit.config(state="normal"))

def prompt_authentication():
    """Shows the big 'Authenticate Now' button if cookies are missing or expired."""
    update_status("Session expired or missing.")
    root.after(0, lambda: btn_auth.pack(pady=10))

def update_location_dropdown(locations):
    """Fills Dropdown 2 with the room names."""
    combo_location['values'] = locations
    if locations:
        combo_location.current(0) # Automatically highlight the first room
    enable_ui()
    update_status("Ready.")

# --- STEP 6: USER ACTIONS (What happens when you click things) ---

def on_floor_change(event):
    """Triggered automatically when you pick a new floor in Dropdown 1."""
    selected_floor = floor_var.get()
    # Start a background thread to fetch the new floor's data
    threading.Thread(target=fetch_and_parse_floor, args=(selected_floor,)).start()

def on_submit():
    """Triggered when you click 'Copy Data to Clipboard'."""
    location = location_var.get()
    
    # Catch errors if they somehow clicked without picking a room
    if not location or location not in current_floor_data:
        messagebox.showerror("Error", "Please select a valid location.")
        return
        
    # Grab the data for the specific room they chose
    data = current_floor_data[location]
    
    # Format the string exactly how you wanted it
    final_string = f"{data['T']}, {data['H']}, {global_pressure}hPa"
    
    # Copy the value into the Windows clipboard and flush it to the OS immediately
    root.clipboard_clear()
    root.clipboard_append(final_string)
    root.update()
    
    # Show a confirmation dialog with the copied value
    messagebox.showinfo("Data Copied!", f"{location}: {final_string}")

def on_auth_click():
    """Triggered if you click 'Authenticate Now'."""
    btn_auth.config(state="disabled") # Prevent double-clicking
    # Run the heavy Playwright login in the background
    threading.Thread(target=authenticate_with_playwright).start()

# --- STEP 7: BUILDING THE VISUAL WINDOW ---

# Create the main application window
root = tk.Tk()
root.title("Environmental Data Fetcher") # The text at the top of the window
# Add icon to the window (Make sure to have an 'app_icon.ico' file or change this line to match your icon's name)
root.iconbitmap("app_icon.ico")          
root.geometry("350x300")                 # Width x Height in pixels
root.resizable(False, False)             # Prevent the user from dragging to resize it

# Create a 'Frame' (like an invisible box to keep everything padded and neat)
frame = ttk.Frame(root, padding=20)
frame.pack(fill=tk.BOTH, expand=True)

# Create Dropdown 1: Floor Selection
ttk.Label(frame, text="Select Floor:").pack(anchor=tk.W) # The label above the box
floor_var = tk.StringVar(value=DEFAULT_FLOOR) # A variable that tracks what is selected
combo_floor = ttk.Combobox(frame, textvariable=floor_var, values=list(FLOORS.keys()), state="readonly")
combo_floor.pack(fill=tk.X, pady=(0, 15)) # Add it to the window with some padding
combo_floor.bind("<<ComboboxSelected>>", on_floor_change) # Link it to our background function

# Adding a small note under Dropdown 1 to remind users to refresh data when they switch floors
ttk.Label(frame, text="* Note: Reselect a floor to refresh its data.", foreground="gray", 
          font=("Segoe UI", 8, "italic")).pack(anchor=tk.W, pady=(0, 15))

# Create Dropdown 2: Location Selection
ttk.Label(frame, text="Select Location:").pack(anchor=tk.W)
location_var = tk.StringVar()
combo_location = ttk.Combobox(frame, textvariable=location_var, state="readonly")
combo_location.pack(fill=tk.X, pady=(0, 20))

# Create the main Submit Button
btn_submit = ttk.Button(frame, text="Copy Data to Clipboard", command=on_submit)
btn_submit.pack(fill=tk.X)

# Create the Auth Button (We pack this later, ONLY if it's needed)
btn_auth = ttk.Button(frame, text="Authenticate Now", command=on_auth_click)

# Create the tiny status label at the very bottom of the window
lbl_status = ttk.Label(root, text="Initializing...", foreground="gray")
lbl_status.pack(side=tk.BOTTOM, pady=5)

# --- STEP 8: IGNITION ---

# Right as the window opens, start a background thread to do a Test Ping 
# using the default floor (Level 5). This checks if our cookies are alive.
threading.Thread(target=fetch_and_parse_floor, args=(DEFAULT_FLOOR,)).start()

# Tell Tkinter to keep the window open and listen for clicks indefinitely
root.mainloop()