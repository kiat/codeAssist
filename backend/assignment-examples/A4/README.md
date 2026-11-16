# A4: Fractions (Java, multi-file)

A Java example assignment in the Gradescope autograder format. Students write two classes, `Fraction` and `FractionCalculator`, and the second one uses the first.

| File | What it is |
|---|---|
| `A4.zip` | The autograder to upload in CodeAssist. Built from `autograder/`. |
| `autograder/` | Source of the zip: `setup.sh`, `run_autograder`, the tests and the grader. |
| `Fraction.java`, `FractionCalculator.java` | Reference solution (20/20). |
| `*_TEMPLATE.java` | Starter code for students. It compiles and scores 0/20. |
| `Fractions_Assignment_Text.txt` | The assignment handout. |

## Using it in CodeAssist

1. Create an assignment with file upload enabled, **Language** set to Java, and **Required File Name(s)** set to `Fraction.java, FractionCalculator.java`.
2. Upload `A4.zip` as the autograder. The first build installs a JDK and takes about a minute.
3. Students upload both `.java` files at once, or one `.zip` containing them. A folder inside the zip and macOS `__MACOSX` entries are fine.

Students can also use the code editor: enable it, and both files open pinned. Optionally upload `Fraction_TEMPLATE.java` and `FractionCalculator_TEMPLATE.java` as **Starter Files**, renamed to `Fraction.java` and `FractionCalculator.java` first. A submission missing a required file is rejected with the missing name.

## How grading works

- `setup.sh` installs `openjdk-17-jdk-headless`. Change `JDK_VERSION` there to use 11 or 21.
- JUnit 4.13.2 and Hamcrest 1.3 ship in `autograder/lib/` (licenses in `lib/LICENSES.md`), so nothing is downloaded at grading time.
- `run_autograder` collects the student's `.java` files from `/autograder/submission`, unzipping any `.zip`. It then:
  - checks that the required files are present
  - compiles them with the tests
  - runs `grader.Runner`, which writes `/autograder/results/results.json`
- Each test's name and points come from `@GradedTest(name = ..., points = ...)` in `autograder/src/tests/`. Each test has a 2 second timeout.
- A missing file or a compile error produces a single failed entry. Its output is the problem (for compile errors, the `javac` messages), so students see what went wrong instead of "autograder crashed".
- `TOTAL_POINTS` in `run_autograder` must equal the sum of the `@GradedTest` points. `test/unit/test_assignment_examples.py` checks this.

## Changing the tests

Edit `autograder/`, then rebuild the zip from inside that folder (the zip must contain the files, not the folder):

```bash
cd backend/assignment-examples/A4/autograder
rm -f ../A4.zip && zip -q -X -r ../A4.zip setup.sh run_autograder src lib
```

`test/unit/test_assignment_examples.py` fails if `A4.zip` and `autograder/` get out of sync.
