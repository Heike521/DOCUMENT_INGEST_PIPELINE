# File name: main.py
# Purpose: Application entry point and example configuration output
# Last change: 17.02.2026

# Purpose:
# - Imports the central EnvSettings class from the configuration package.
# - Starts the application via a dedicated main() function.
from app_config.env_settings import EnvSettings


# Purpose:
# - Creates an EnvSettings instance.
# - Prints a few example configuration values for a quick sanity check.
# Input:
# - None (environment variables are read via EnvSettings).
# Output:
# - None (output is written via print()).
def main() -> None:
    '''
    Application entry point.

    Creates an EnvSettings instance (loading environment variables) and prints
    a small subset of configuration values for a quick sanity check.
    '''
    settings: EnvSettings = EnvSettings()

    print(settings.pg_host)
    print(settings.pg_port)
    print(settings.webhook_url)


# Purpose:
# - Ensures main() runs only when this file is executed directly.
if __name__ == "__main__":
    main()
