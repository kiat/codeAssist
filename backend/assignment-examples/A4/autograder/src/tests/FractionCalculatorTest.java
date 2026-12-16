import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertThrows;

import grader.GradedTest;
import org.junit.FixMethodOrder;
import org.junit.Test;
import org.junit.runners.MethodSorters;

// Tests run and are listed in the order they appear here.
@FixMethodOrder(MethodSorters.NAME_ASCENDING)
public class FractionCalculatorTest {

    @Test(timeout = 2000)
    @GradedTest(name = "Calculator: parses fractions and whole numbers", points = 2)
    public void test01Parses() {
        assertEquals("parse(\"3/4\")", new Fraction(3, 4), FractionCalculator.parse("3/4"));
        assertEquals("parse(\" -6/8 \")", new Fraction(-3, 4), FractionCalculator.parse(" -6/8 "));
        assertEquals("parse(\"5\")", new Fraction(5), FractionCalculator.parse("5"));
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Calculator: rejects invalid fractions", points = 1)
    public void test02RejectsInvalid() {
        assertThrows("parse(\"abc\") should throw IllegalArgumentException",
                IllegalArgumentException.class, () -> FractionCalculator.parse("abc"));
        assertThrows("parse(\"1/0\") should throw IllegalArgumentException",
                IllegalArgumentException.class, () -> FractionCalculator.parse("1/0"));
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Calculator: evaluates + and -", points = 2)
    public void test03AddAndSubtract() {
        assertEquals("evaluate(\"1/2 + 1/3\")", "5/6", FractionCalculator.evaluate("1/2 + 1/3"));
        assertEquals("evaluate(\"3/4 - 1/4\")", "1/2", FractionCalculator.evaluate("3/4 - 1/4"));
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Calculator: evaluates * and /", points = 2)
    public void test04MultiplyAndDivide() {
        assertEquals("evaluate(\"2/3 * 3/4\")", "1/2", FractionCalculator.evaluate("2/3 * 3/4"));
        assertEquals("evaluate(\"1/2 / 1/4\")", "2", FractionCalculator.evaluate("1/2 / 1/4"));
    }

    @Test(timeout = 2000)
    @GradedTest(name = "Calculator: returns ERROR for bad input", points = 1)
    public void test05Errors() {
        assertEquals("evaluate(\"1/2 / 0\")", "ERROR", FractionCalculator.evaluate("1/2 / 0"));
        assertEquals("evaluate(\"1/2 ^ 1/3\")", "ERROR", FractionCalculator.evaluate("1/2 ^ 1/3"));
        assertEquals("evaluate(\"1/2 +\")", "ERROR", FractionCalculator.evaluate("1/2 +"));
    }
}
