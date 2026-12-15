import re
import unittest

from build_quiz import _check_code_step, load_code_bank


class ClockPlacementTest(unittest.TestCase):
    def test_clock_placement(self):
        bank, errors = load_code_bank(check_source=False)
        self.assertFalse(errors, errors)
        questions = {q["id"]: q for q in bank}
        for number, devices in {
            3: ["TIM3"], 4: ["USART1"], 8: ["TIM2"], 9: ["USART1"],
            13: ["TIM2"], 14: ["USART1"], 15: ["USART1", "TIM3"],
        }.items():
            q = questions[f"CODE-{number:02}"]
            for mode, route in q["modes"].items():
                with self.subTest(question=q["id"], mode=mode):
                    self.check_route(mode, route, devices)

    def check_route(self, mode, route, devices):
        steps = route["steps"]
        i = next(i for i, s in enumerate(steps) if "void GPIO_Config(" in s["referenceCode"])
        gpio, config = steps[i:i + 2]
        pins, code = gpio["referenceCode"], config["referenceCode"]
        self.assertIn(pins, route["fullReferenceCode"])
        self.assertIn(code, route["fullReferenceCode"])
        self.assertNotRegex(pins, r"APB1|USART1|TIM[23]|<<\s*14\b")
        for device in devices:
            bus, bit = {"TIM2": (1, 0), "TIM3": (1, 1), "USART1": (2, 14)}[device]
            mask = f"RCC_APB{bus}Periph_{device}" if mode == "std" else f"(1u << {bit})"
            clock = (f"RCC_APB{bus}PeriphClockCmd({mask}, ENABLE);" if mode == "std"
                     else f"RCC->APB{bus}ENR |= {mask};")
            body = code.split(f"void {device}_Config(void)")[1].split("\n}")[0]
            self.assertEqual(re.findall(r"RCC[^;]+;", body), [clock])
            first_field = re.search(r"\b(USART_BaudRate|BRR|TIM_Prescaler|PSC)\b", body)
            self.assertLess(body.index(clock), first_field.start())

            with self.assertRaisesRegex(ValueError, "GPIO_Config"):
                _check_code_step(dict(gpio, referenceCode=pins.replace("{", "{\n    " + clock, 1)), mode)
            missing = code.replace(clock, "")
            with self.assertRaisesRegex(ValueError, device + "_Config"):
                _check_code_step(dict(config, referenceCode=missing), mode)

            if device == "USART1":
                port = "RCC_APB2Periph_GPIOA" if mode == "std" else "(1u << 2)"
                for combined in (f"{mask} | {port}", f"{port} | {mask}"):
                    _check_code_step(dict(config, referenceCode=code.replace(mask, combined)), mode)
                    with self.assertRaisesRegex(ValueError, "GPIO_Config"):
                        _check_code_step(dict(gpio, referenceCode=pins.replace(port, combined)), mode)
            if len(devices) == 2:
                misplaced = missing.replace("    RCC", "    " + clock + "\n    RCC")
                with self.assertRaisesRegex(ValueError, device + "_Config"):
                    _check_code_step(dict(config, referenceCode=misplaced), mode)

        if len(devices) == 2:
            renamed = code.replace("USART1_Config", "setup1").replace("TIM3_Config", "setup2")
            _check_code_step(dict(config, referenceCode=renamed), mode)
            merged = renamed.replace("}\n\nvoid setup2(void)\n{", "") + "\nvoid setup2(void) {}"
            with self.assertRaisesRegex(ValueError, "_Config"):
                _check_code_step(dict(config, referenceCode=merged), mode)


if __name__ == "__main__":
    unittest.main()
