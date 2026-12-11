// copy

def copy_int_array(int[] source, int[] destination) -> bool {
    if (len(destination) != len(source)) {
        return false;
    }
    int i = 0;
    while (i < len(source)) {
        destination[i] = source[i];
        i += 1;
    }
    return true;
}

def copy_bool_array(bool[] source, bool[] destination) -> bool {
    if (len(destination) != len(source)) {
        return false;
    }
    int i = 0;
    while (i < len(source)) {
        destination[i] = source[i];
        i += 1;
    }
    return true;
}

def clone_int_array(int[] source) -> int[] {
    int[] copy = new int[len(source)];
    copy_int_array(source, copy);
    return copy;
}

def clone_bool_array(bool[] source) -> bool[] {
    bool[] copy = new bool[len(source)];
    copy_bool_array(source, copy);
    return copy;
}

// print, println

def print_int_array(int[] source) {
    print("[");
    int i = 0;
    while (i < len(source)) {
        if (i > 0) {print(", ");}
        print(source[i]);
        i += 1;
    }
    print("]");
}

def println_int_array(int[] source) {
    print_int_array(source);
    print_char('\n');
}

def print_bool_array(bool[] source) {
    print("[");
    int i = 0;
    while (i < len(source)) {
        if (i > 0) {print(", ");}
        print(source[i]);
        i += 1;
    }
    print("]");
}

def println_bool_array(bool[] source) {
    print_bool_array(source);
    print_char('\n');
}

def print_str_array(str[] source) {
    print("[");
    int i = 0;
    while (i < len(source)) {
        if (i > 0) {print(", ");}
        print(source[i]);
        i += 1;
    }
    print("]");
}

def println_str_array(str[] source) {
    print_str_array(source);
    print_char('\n');
}
