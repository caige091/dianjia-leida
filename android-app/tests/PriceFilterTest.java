import com.chargetime.app.PriceFilter;
import com.chargetime.app.PriceFilter.Mode;
import com.chargetime.app.PriceFilter.Period;
import com.chargetime.app.PriceFilter.Result;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;

public final class PriceFilterTest {
    private static int count;
    private static void check(boolean value, String label) {
        count++;
        if (!value) throw new AssertionError(label);
    }
    public static void main(String[] args) {
        List<Period> p = Arrays.asList(new Period(0, 360, 0.5),
                new Period(360, 720, 1.0), new Period(720, 1440, 0.7));
        Result boundary = PriceFilter.evaluate(p, 300, 360);
        check(boundary.complete && boundary.minPrice == 0.5 && boundary.maxPrice == 0.5,
                "end of interval is excluded");
        Result after = PriceFilter.evaluate(p, 360, 361);
        check(after.complete && after.minPrice == 1.0, "start of next interval included");
        Result cross = PriceFilter.evaluate(p, 1380, 60);
        check(cross.complete && cross.minPrice == 0.5 && cross.maxPrice == 0.7, "cross midnight");
        check(cross.matches(null, 0.6, Mode.MINIMUM), "minimum mode");
        check(!cross.matches(null, 0.6, Mode.MAXIMUM), "maximum mode");
        check(!cross.matches(0.6, null, Mode.ALL), "all prices must meet lower bound");
        check(cross.matches(0.5, 0.7, Mode.ALL), "price bounds inclusive");
        check(!cross.matches(0.8, 0.5, Mode.MINIMUM), "reversed bounds invalid");
        check(!cross.matches(Double.NaN, null, Mode.ALL), "NaN bound invalid");
        Result full = PriceFilter.evaluate(p, 600, 600);
        check(full.complete && full.minPrice == 0.5 && full.maxPrice == 1.0, "equal is full day");
        List<Period> late = Arrays.asList(new Period(1, 360, 0.5), new Period(360, 1440, 1.0));
        Result missing = PriceFilter.evaluate(late, 1439, 1);
        check(!missing.complete && missing.hasPrice && !missing.matches(null, null, Mode.MINIMUM),
                "missing 00:00 is never treated as priced");
        check(PriceFilter.evaluate(late, 1, 10).complete, "coverage after first minute");
        Result nullPrice = PriceFilter.evaluate(Arrays.asList(new Period(0, 500, null),
                new Period(500, 1440, 1.0)), 400, 600);
        check(!nullPrice.complete && !nullPrice.matches(null, null, Mode.ALL), "null is missing price");
        Result empty = PriceFilter.evaluate(Collections.<Period>emptyList(), 400, 600);
        check(!empty.complete && !empty.hasPrice, "empty periods");
        Result unordered = PriceFilter.evaluate(Arrays.asList(new Period(360, 1440, 1.0),
                new Period(0, 360, 0.5)), 300, 400);
        check(unordered.complete && unordered.minPrice == 0.5 && unordered.maxPrice == 1.0,
                "coverage is independent of order");
        Result invalid = PriceFilter.evaluate(Arrays.asList(new Period(0, 1440, Double.NaN)), 1, 2);
        check(!invalid.complete && !invalid.hasPrice, "invalid price ignored");
        System.out.println("PriceFilter: " + count + " checks passed");
    }
}
