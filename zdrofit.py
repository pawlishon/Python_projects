from datetime import datetime, timedelta
import re
import time as time_module

from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


SCHEDULE_URL = "https://zdrofit.pl/kluby-fitness/gdansk-morena/grafik-zajec"
SUCCESS_TEXTS = (
	"jesteś zapisany",
	"jesteś zapisana",
	"zostałeś zapisany",
	"zostałaś zapisana",
	"zapisano na zajęcia",
	"rezerwacja została potwierdzona",
	"wypisz się",
	"zrezygnuj z zajęć",
)
def get_selected_day_label(driver):
	selected_days = driver.find_elements(
		By.CSS_SELECTOR, "[role='option'][aria-selected='true']"
	)
	return selected_days[0].text.strip() if selected_days else ""


def selected_day_matches_date(day_label, class_date):
	date_value = datetime.strptime(class_date, "%Y-%m-%d")
	# The schedule's selected-day chip exposes only weekday + day number,
	# e.g. "CZ 1"; month and year are not part of that accessible label.
	return re.search(rf"(?<!\d){date_value.day}(?!\d)", day_label) is not None


def restore_selected_day(driver, day_label):
	if not day_label:
		return False
	options = driver.find_elements(By.CSS_SELECTOR, "[role='option']")
	for option in options:
		if option.text.strip() == day_label:
			if option.get_attribute("aria-selected") != "true":
				option.click()
			WebDriverWait(driver, 10).until(
				lambda current_driver: get_selected_day_label(current_driver)
				== day_label
			)
			return True
	return False


def find_matching_class(driver, class_name, class_time):
	for item in driver.find_elements(By.CSS_SELECTOR, "main li"):
		times = item.find_elements(By.TAG_NAME, "time")
		if not times or times[0].text.strip() != class_time:
			continue
		links = item.find_elements(By.TAG_NAME, "a")
		name_link = next(
			(
				link
				for link in links
				if "/zajecia/" in (link.get_attribute("href") or "")
			),
			None,
		)
		if name_link and name_link.text.strip() == class_name:
			return item
	return None


def find_signup_link(class_item):
	for link in class_item.find_elements(By.TAG_NAME, "a"):
		if link.text.strip().casefold() in (
			"zapisz się",
			"zapisz się (lista rezerwowa)",
		):
			return link
	return None


def page_shows_success(driver):
	page_text = driver.find_element(By.TAG_NAME, "body").text.casefold()
	return any(message in page_text for message in SUCCESS_TEXTS)


def find_signup_button(driver):
	for button in driver.find_elements(By.TAG_NAME, "button"):
		if button.text.strip().casefold() in (
			"zapisz się",
			"zapisz się (lista rezerwowa)",
		):
			return button
	return None


def main():
	class_date = input("Class date (YYYY-MM-DD): ").strip()
	class_time = input("Class start time (HH:MM): ").strip()
	run_time = input("Start trying at what time today? [11:00]: ").strip() or "11:00"
	try:
		datetime.strptime(class_date, "%Y-%m-%d")
		target_time = datetime.strptime(run_time, "%H:%M").time()
	except ValueError:
		print("Enter the class date as YYYY-MM-DD and the run time as HH:MM.")
		return

	driver = webdriver.Chrome()
	wait = WebDriverWait(driver, 20)
	try:
		driver.get(SCHEDULE_URL)
		wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "main")))
		print(
			"In Chrome, log in and select the requested class date "
			f"({class_date}) in the schedule. Then return here."
		)
		input("Press Enter after selecting the correct date...")
		selected_day_label = get_selected_day_label(driver)
		if not selected_day_matches_date(selected_day_label, class_date):
			print(
				f"Selected schedule day '{selected_day_label}' does not match "
				f"{class_date}. Select the correct date and restart."
			)
			return

		classes = set()
		for item in driver.find_elements(By.CSS_SELECTOR, "main li"):
			times = item.find_elements(By.TAG_NAME, "time")
			if not times or times[0].text.strip() != class_time:
				continue
			links = item.find_elements(By.TAG_NAME, "a")
			name_link = next(
				(
					link
					for link in links
					if "/zajecia/" in (link.get_attribute("href") or "")
				),
				None,
			)
			if name_link and name_link.text.strip():
				classes.add(name_link.text.strip())

		if not classes:
			print(f"No class found at {class_time} on the selected schedule date.")
			return

		class_names = sorted(classes)
		for index, class_name in enumerate(class_names, start=1):
			print(f"{index}. {class_name} at {class_time}")

		if len(class_names) == 1:
			choice = 1
		else:
			choice = int(input("Choose the class number to book: ").strip())
			if choice < 1 or choice > len(class_names):
				raise ValueError("That class number is not in the list.")

		class_name = class_names[choice - 1]
		schedule_url = driver.current_url
		now = datetime.now()
		target = now.replace(
			hour=target_time.hour,
			minute=target_time.minute,
			second=0,
			microsecond=0,
		) - timedelta(seconds=10)
		print(
			f"Armed for {class_name} on {class_date} at {class_time}. "
			f"Attempts start 10 seconds before {target_time.strftime('%H:%M')} local time."
		)
		while datetime.now() < target:
			time_module.sleep(min(1, (target - datetime.now()).total_seconds()))

		attempt = 0
		while True:
			attempt += 1
			try:
				if driver.current_url != schedule_url:
					driver.get(schedule_url)
				else:
					driver.refresh()
				wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "main")))

				if not restore_selected_day(driver, selected_day_label):
					print(
						"The selected class date was not available after reload. "
						"Leaving the browser open for you to check."
					)
					input("Press Enter to close Chrome...")
					return

				class_item = find_matching_class(driver, class_name, class_time)
				booking_link = find_signup_link(class_item) if class_item else None
				if booking_link is None:
					if class_item and any(
						status in class_item.text.casefold()
						for status in SUCCESS_TEXTS
					):
						print("The schedule indicates that you are signed up.")
						input("Press Enter to close Chrome...")
						return
					print(f"Attempt {attempt}: signup is not open yet; retrying in 1 second.")
					time_module.sleep(1)
					continue

				booking_url = booking_link.get_attribute("href")
				driver.get(booking_url)
				wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "main")))
				if page_shows_success(driver):
					print("The site indicates that you are already signed up.")
					input("Press Enter to close Chrome...")
					return

				booking_button = find_signup_button(driver)
				if booking_button is None:
					print("No signup button is available; retrying in 1 second.")
					time_module.sleep(1)
					continue

				print(f"Attempt {attempt}: submitting signup for {class_name} at {class_time}.")
				booking_button.click()
				time_module.sleep(1)
				if page_shows_success(driver):
					print("Signup appears successful. Check Chrome for the final status.")
					input("Press Enter to close Chrome...")
					return

				# Refresh the detail page to distinguish a rejected attempt from an
				# accepted booking before submitting again.
				driver.refresh()
				wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "main")))
				if page_shows_success(driver):
					print("Signup appears successful. Check Chrome for the final status.")
					input("Press Enter to close Chrome...")
					return
				if find_signup_button(driver) is None:
					print(
						"The result is unclear and the signup button is no longer shown. "
						"Stopped to avoid submitting a duplicate; verify the booking in Chrome."
					)
					input("Press Enter to close Chrome...")
					return
			except (TimeoutException, WebDriverException) as error:
				print(
					f"Attempt {attempt} failed ({error.__class__.__name__}); "
					"retrying in 1 second."
				)
				driver.get(schedule_url)
				time_module.sleep(1)
	except TimeoutException:
		print("The schedule did not load in time. Check your connection and try again.")
		input("Press Enter to close Chrome...")
	finally:
		driver.quit()


if __name__ == "__main__":
	main()
