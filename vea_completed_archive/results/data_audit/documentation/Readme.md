# VEA industrial load profile data
Published under the CC-BY-4.0 license with permission of the VEA Federal Association of Energy Consumers (VEA Bundesverband der Energie-Abnehmer, short: "VEA") in Germany by Paul Hendrik Tiemann.

## Description
The data consists of 5359 one-year quarterhourly industrial load profiles (2016, leap year, 35136 values).
Each describes the electricity consumption of one industrial or commercial site in Germany used for official accounting.
Local electricity generation was excluded from the data as far as it could be discovered (no guarantee of completeness).
Together with the load profiles comes respective master data of the industrial sites as well as the information whether each quarterhour was a high load time of the connected German grid operator in 2016.

The data was collected by the VEA.
The data set as a whole was assembled by Paul Hendrik Tiemann in 2017 by selecting complete load profiles without effects of renewable generation from a VEA internal database.
It is a research data set and was used for master theses and publications.

## Data definition

### File list
- load_profiles_tabsep.csv: load profile data as tabulator separated text file
- master_data_tabsep.csv: master data as tabulator separated text file
- hlt_profiles_tabsep.csv: high load time profile data as tabulator separated text file
- License.txt: CC-BY-4.0 license file
- master_data.metadata.json: by open energy platform generated metadata

### Load profiles and high load times
- id: Same id used as in master data
- subsequent columns: each labeled with "time" plus an integer from 0 to 35135, where each column represents a 15-minute block of time in consecutive order. 
  - time0 = 00:00 to 00:15 on January 1, 2016.
  - time35135 = 23:45 to 24:00 on December 31, 2016.

### Master data
- id: Id used for each industrial site data set. It is used unifiedly for the master, load and high load times data.
- sector group id: Code for partitioning of German economic sector groups according to "Klassifikation der Wirtschaftszweige" (2008)
- sector group: Label for partitioning of German economic sector groups according to "Klassifikation der Wirtschaftszweige" (2008)
- power_price_over_2500h_eur_per_kw: Applied power price of grid fee from grid operator for peak load in kw if energy consumption divided by peak load lies above 2500h.
- energy_price_over_2500h_eur_per_kwh: Applied energy price of grid fee from grid operator for total energy consumption if energy consumption divided by peak load lies above 2500h.
- power_price_under_2500h_eur_per_kw: Applied power price of grid fee from grid operator for peak load in kw if energy consumption divided by peak load lies below 2500h.
- energy_price_under_2500h_eur_per_kwh: Applied energy price of grid fee from grid operator for total energy consumption if energy consumption divided by peak load lies below 2500h.
- zip_code: The first two digits of the German zip code.
- grid level: German label for connected grid level (NS for Niederspannung = low voltage, MS/NS for direct connection to transformator between low and medium voltage, MS for Mittelspannung = medium voltage)

## Data representation
All csv files are tabulator separated.

### Load profiles
Float values with decimal point "." (english representation) and unit of the quarterhourly load values is kilowatt (kW).

### High load times
Quarterhour was high load time: 1 (yes) and 0 (no)

## Example python code to load data
import pandas as pd
df = pd.read_csv(filepath, sep='\t')