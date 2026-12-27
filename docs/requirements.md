# AutoSys requirements

Revised 26 December 2026 to match the system as built. This is the master copy: tables 3.4 and 3.5
of the report use the same text, and `docs/test_cases/` reads its requirement numbers from here.

FR1 to FR10 and NFR1 to NFR7 keep their original numbers and subjects. FR11 to FR17 and
NFR8 to NFR10 are new.

## Functional requirements

| No. | Requirement | Description |
|---|---|---|
| FR1 | Symptom Input | The system shall allow users to choose a vehicle (make, model, year and mileage) and select its symptoms from a grouped checklist on a web form, including makes and models that are not in the list. |
| FR2 | Fault Diagnosis Output | The system shall process the selected symptoms with the trained classification model and show the three most likely fault groups with their probabilities, the symptoms that weighed most, and a notice that the technician makes the final decision. |
| FR3 | Parts Recommendation | The system shall show the parts usually needed for each likely fault, with their typical quantity and current stock. |
| FR4 | Inventory Viewing | The system shall allow managers and technicians to view the stock level, price, reorder point and status of every registered part. |
| FR5 | Demand Forecasting | The system shall forecast the demand of each part for the next three months, with a 95% interval, when the part has at least 12 months of history, and use the forecast to set its reorder point. |
| FR6 | Inventory Alerts | The system shall warn users about parts at or below their reorder point and suggest an order quantity for parts that have a forecast. |
| FR7 | User Authentication | The system shall provide secure sign in and sign out, and allow managers to create technician accounts. |
| FR8 | Dashboard Reporting | The system shall provide a dashboard for each role: diagnosis activity, stock health and demand forecast for managers, and their own diagnoses for technicians. |
| FR9 | Data Entry for Sales | The system shall allow managers to record sales, restocks and adjustments, and to import past sales from a CSV file. |
| FR10 | Search and Filter | The system shall allow users to search and filter parts by name, part number, category and stock status, sort them by quantity, and search diagnoses by vehicle make and model, fault and status. |
| FR11 | Fault Confirmation and Parts Usage | The system shall allow the technician to confirm the actual fault once, record the parts used, and take those parts out of stock. |
| FR12 | Notes and Scan Codes | The system shall suggest symptoms from the technician's typed notes and OBD-II scan codes, and show what each known code points to beside the prediction. |
| FR13 | Parts Management | The system shall allow managers to add, edit and delete parts, and shall refuse to delete a part that has stock movements. |
| FR14 | Data Export | The system shall allow users to download the parts list and the diagnosis history as CSV files, and managers to download the stock movements, using the filters on the page. |
| FR15 | Audit Log and Model Information | The system shall record key user actions in an audit log and show managers the active models with their evaluation results. |
| FR16 | Arabic Interface | The system shall offer the sign in page and every technician page in Arabic, laid out from right to left. |
| FR17 | Learning from Confirmed Diagnoses | The system shall count confirmed workshop diagnoses, leaving out demo records, and make them available for retraining the diagnosis model once there are 100. |

## Non-functional requirements

| No. | Attribute | Description |
|---|---|---|
| NFR1 | Performance | Every page, including diagnosis results and stored forecasts, shall load within 3 seconds under normal operating conditions. Recalculating all forecasts is a batch job and is not covered by this limit. |
| NFR2 | Usability | The system shall be usable by workshop staff without technical training, with clear messages when an entry is wrong. |
| NFR3 | Reliability | The diagnosis model shall return the same result every time it is given the same input. |
| NFR4 | Scalability | The system shall accept new vehicle makes and models, parts, part categories and sales records without a change to the database structure. |
| NFR5 | Security | The system shall store passwords only as hashes, protect every form against forged requests, and limit each page to the roles allowed to use it. |
| NFR6 | Maintainability | The code shall be modular and documented, with business logic separate from the pages and an automated test suite that covers every module. |
| NFR7 | Availability | The system shall work in a standard web browser on a desktop or a phone, with nothing to install on the user's device. |
| NFR8 | Recoverability | The system shall allow the database to be backed up and restored, and save a safety copy before each restore. |
| NFR9 | Privacy | The system shall store vehicle details only. It shall store no customer personal data and shall not keep the technician's typed notes. |
| NFR10 | Data Integrity | Every stock change shall be recorded as a stock movement, stock shall never fall below zero, and a change that fails shall leave nothing half saved. |
